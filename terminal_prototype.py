# Imports
import atexit
import colorsys
import io
import json
import math
import os
import random
import select
import shutil
import signal
import sys
import textwrap
import time
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from enum import Enum
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import termios
    import tty


GAME_VERSION = "0.4.3"


def clear():
    """Clear the terminal on Windows, macOS, and Linux."""
    os.system("cls" if os.name == "nt" else "clear")


# ======================================================================
# Balance Constants
# ======================================================================
STARTING_BALANCE = 150.00
TURNS_PER_MONTH = 30
INITIAL_TAX_RATE = 0.10
MAX_TAX_RATE = 0.30
TAX_RATE_GROWTH = 1.10
MIN_JUICE_PRICE = 0.01
MAX_JUICE_PRICE_MULTIPLIER = 2.0
# Wholesale lets the player clear stock without a customer, but pays half
# retail, requires the shop to be open, and gets no cashier multiplier.
WHOLESALE_PRICE_RATE = 0.5

MAX_CUSTOMERS = 5
CUSTOMER_MIN_ORDER = 1
CUSTOMER_MAX_ORDER = 6
CUSTOMER_MIN_PATIENCE = 8
CUSTOMER_MAX_PATIENCE = 14
CUSTOMER_ARRIVAL_MIN = 3
CUSTOMER_ARRIVAL_MAX = 7
CUSTOMER_MIN_SATISFACTION = 60
CUSTOMER_MAX_SATISFACTION = 100
CUSTOMER_PATIENCE_BONUS_DIVISOR = 10
CUSTOMER_PRICE_WILLINGNESS_DIVISOR = 200.0
STARTING_UNLOCKED_JUICES = ["apple juice"]
WIN_TARGET_BALANCE = 2000.00

# Staff work part-time in this small shop, so monthly wages stay in line with
# the profit from a handful of juice orders.
STAFF_HOURS_PER_MONTH = 20.0
CHEF_WORTH_PER_REST_REDUCTION = 5.0
EXPERT_CHEF_ORDERS_PER_TURN = 2
DEFAULT_STAFF_SUPPLY_BUDGET = 25.0
MAX_STAFF_SUPPLY_BUDGET = 10000.0
CASHIER_WORTH_PER_BONUS = 50.0
MAX_CASHIER_MULTIPLIER = 2.0
# Cashiers are the only staff who bring money in, so they keep a short
# cooldown; a long rest made their income invisible in the monthly total.
CASHIER_REST_TURNS = 2
STAFF_ACTIVITY_LOG_LIMIT = 10

# ======================================================================
# Variable Definitions
# ======================================================================
balance = STARTING_BALANCE
cart = []
inventory = []
staff_list = []
customer_list = []
month = 1
turns_left_in_month = TURNS_PER_MONTH
tax_rate = INITIAL_TAX_RATE
customer_arrival_in = random.randint(CUSTOMER_ARRIVAL_MIN, CUSTOMER_ARRIVAL_MAX)
shop_open = True
game_over = False
game_won = False
unlocked_juices = list(STARTING_UNLOCKED_JUICES)
staff_supply_budget = DEFAULT_STAFF_SUPPLY_BUDGET
auto_supply_spent = 0.0
# Cashier sales earned since the last payroll, shown on Advance Month.
staff_earnings_since_payroll = 0.0
# Monthly profit counters used as the tax base.
monthly_revenue = 0.0
monthly_ingredient_spend = 0.0
shop_items = {
    "apple": 1.00,
    "banana": 0.50,
    "orange": 0.75,
    "grapes": 2.00,
    "watermelon": 3.00,
}

juice_recipes = {
    "apple juice": ["apple"],
    "banana juice": ["banana", "banana"],
    "orange juice": ["orange", "orange"],
    "grape juice": ["grapes", "grapes", "grapes"],
    "watermelon juice": ["watermelon", "watermelon"],
    "fruit punch": ["apple", "banana", "orange", "grapes", "watermelon"],
}

DEFAULT_JUICE_PRICES = {
    "apple juice": 3.00,
    "banana juice": 3.00,
    "orange juice": 4.00,
    "grape juice": 12.00,
    "watermelon juice": 12.00,
    "fruit punch": 15.00,
}
juice_prices = dict(DEFAULT_JUICE_PRICES)


def get_max_juice_price(juice_name):
    return round(
        DEFAULT_JUICE_PRICES[juice_name] * MAX_JUICE_PRICE_MULTIPLIER,
        2,
    )

made_juices = {juice_name: 0 for juice_name in juice_recipes}


class ExitPrompt(str):
    """Sentinel for breaking out of the innermost prompt loop."""

    def strip(self, *args, **kwargs):
        return self

    def lower(self):
        return "exit"

    def isdigit(self):
        return False


EXIT_PROMPT = ExitPrompt("exit")


class Person:
    def __init__(self, name: str):
        self.name: str = name
        self.person_type: str | None = None

    def return_name(self) -> str:
        return self.name

    def return_type(self) -> str | None:
        return self.person_type


class Staff(Person):
    def __init__(self, name, level, staff_type, hourly_cost=0.0, hourly_worth=0.0, initial_cost=0.0):
        super().__init__(name)
        self.level = level
        self.person_type = staff_type
        self.type = staff_type
        self.role = staff_type
        role_details = staff_roles.get(staff_type, {})
        minimum_cost = float(role_details.get("hourly_cost", 0.0))
        self.hourly_cost = max(float(hourly_cost), minimum_cost)
        self.hourly_worth = float(hourly_worth)
        self.initial_cost = float(initial_cost)
        self.salary = self.hourly_cost * STAFF_HOURS_PER_MONTH

        if level == 1:
            self.wait_time = 5
        elif level == 2:
            self.wait_time = 3
        else:
            self.wait_time = 1

        self.cooldown: int = 0
        self.activity_log: list[str] = []
        self.pending_request: dict[str, Any] | None = None
        self.denied_request_signature: str | None = None

    def log_activity(self, message):
        self.activity_log.insert(0, str(message))
        del self.activity_log[STAFF_ACTIVITY_LOG_LIMIT:]

    def return_name(self) -> str:
        return self.name

    def return_type(self) -> str:
        assert self.person_type is not None
        return self.person_type

    def return_level(self):
        return self.level

    def return_wait(self):
        return self.wait_time

    def __getitem__(self, key):
        return getattr(self, key)

    def __setitem__(self, key, value):
        setattr(self, key, value)

    def get(self, key, default=None):
        return getattr(self, key, default)

    def to_dict(self):
        return {
            "name": self.return_name(),
            "role": self.return_type(),
            "type": self.return_type(),
            "level": self.return_level(),
            "wait_time": self.return_wait(),
            "hourly_cost": self.hourly_cost,
            "hourly_worth": self.hourly_worth,
            "initial_cost": self.initial_cost,
            "salary": self.salary,
            "cooldown": self.cooldown,
            "activity_log": self.activity_log,
            "pending_request": self.pending_request,
            "denied_request_signature": self.denied_request_signature,
        }

    @classmethod
    def from_dict(cls, data):
        """Rebuild a staff member, preserving pay edits for every role."""
        role = str(data.get("role") or data.get("type") or "Amateur Chef")
        level = int(data.get("level", 1))
        name = str(data.get("name", "Unknown"))
        role_details = staff_roles.get(
            role,
            {"hourly_cost": 0.0, "hourly_worth": 0.0, "initial_cost": 0.0},
        )

        if role == "Cashier":
            staff = Cashier(name)
        elif "Chef" in role:
            staff = Chef(name, level)
        else:
            staff = cls(
                name,
                level,
                role,
                role_details["hourly_cost"],
                role_details["hourly_worth"],
                role_details["initial_cost"],
            )

        staff.person_type = role
        staff.type = role
        staff.role = role
        minimum_cost = float(role_details.get("hourly_cost", 0.0))
        loaded_cost = float(data.get("hourly_cost", staff.hourly_cost))
        if not math.isfinite(loaded_cost):
            loaded_cost = minimum_cost
        staff.hourly_cost = max(minimum_cost, loaded_cost)
        loaded_worth = float(data.get("hourly_worth", staff.hourly_worth))
        if not math.isfinite(loaded_worth):
            loaded_worth = float(role_details.get("hourly_worth", 0.0))
        staff.hourly_worth = max(0.0, loaded_worth)
        staff.initial_cost = float(data.get("initial_cost", staff.initial_cost))
        # Salary always follows the hourly rate, so loaded $0 wages can't
        # bypass the minimum wage.
        staff.salary = calculate_staff_salary(staff)
        staff.wait_time = int(data.get("wait_time", staff.wait_time))
        try:
            loaded_cooldown = int(data.get("cooldown", 0))
        except (TypeError, ValueError, OverflowError):
            loaded_cooldown = 0
        staff.cooldown = max(0, loaded_cooldown)

        loaded_log = data.get("activity_log", [])
        if isinstance(loaded_log, list):
            staff.activity_log = [
                str(entry) for entry in loaded_log[:STAFF_ACTIVITY_LOG_LIMIT]
            ]

        loaded_request = data.get("pending_request")
        if (
            isinstance(loaded_request, dict)
            and isinstance(loaded_request.get("ingredients"), dict)
            and "description" in loaded_request
            and "cost" in loaded_request
            and "customer_name" in loaded_request
            and "juice" in loaded_request
            and "juice_quantity" in loaded_request
        ):
            staff.pending_request = dict(loaded_request)
            staff.pending_request["signature"] = get_purchase_request_signature(
                staff.pending_request
            )

        denied_signature = data.get("denied_request_signature")
        if isinstance(denied_signature, str) and denied_signature:
            staff.denied_request_signature = denied_signature

        return staff


class Cashier(Staff):
    def __init__(self, name, level=2):
        role_details = staff_roles["Cashier"]
        super().__init__(
            name,
            level,
            "Cashier",
            role_details["hourly_cost"],
            role_details["hourly_worth"],
            role_details["initial_cost"],
        )


class Chef(Staff):
    def __init__(self, name, level):
        if level == 1:
            role = "Amateur Chef"
        elif level == 2:
            role = "Intermediate Chef"
        else:
            role = "Expert Chef"

        role_details = staff_roles[role]
        super().__init__(
            name,
            level,
            role,
            role_details["hourly_cost"],
            role_details["hourly_worth"],
            role_details["initial_cost"],
        )


class Customer(Person):
    def __init__(self, name, satisfaction=100, order=None, patience=10):
        super().__init__(name)
        self.person_type = "Customer"
        self.type = "Customer"
        self.satisfaction = satisfaction
        self.patience = patience
        self.order = order or {
            "juice": choose_customer_order_juice(),
            "quantity": random.randint(CUSTOMER_MIN_ORDER, CUSTOMER_MAX_ORDER),
        }

    def return_name(self) -> str:
        return self.name

    def return_type(self) -> str:
        assert self.person_type is not None
        return self.person_type

    def to_dict(self):
        return {
            "name": self.return_name(),
            "type": self.return_type(),
            "satisfaction": self.satisfaction,
            "patience": self.patience,
            "order": self.order,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            str(data.get("name", "Unknown")),
            satisfaction=int(data.get("satisfaction", 100)),
            order=data.get("order"),
            patience=int(data.get("patience", 10)),
        )


staff_roles = {
    "Amateur Chef": {
        "hourly_cost": 2.50,
        "hourly_worth": 5.00,
        "initial_cost": 10.00,
    },
    "Intermediate Chef": {
        "hourly_cost": 5.00,
        "hourly_worth": 10.00,
        "initial_cost": 24.50,
    },
    "Expert Chef": {
        "hourly_cost": 7.50,
        "hourly_worth": 15.00,
        "initial_cost": 40.00,
    },
    "Cashier": {
        "hourly_cost": 3.00,
        "hourly_worth": 10.00,
        "initial_cost": 20.75,
    },
}

def resolve_save_directory():
    override = os.environ.get("SUPER_JUICE_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parent / "saves"


SAVE_DIRECTORY = resolve_save_directory()
try:
    SAVE_DIRECTORY.mkdir(parents=True, exist_ok=True)
except OSError:
    pass
SAVE_VERSION = 5

# ======================================================================
# General Helper Functions
# ======================================================================
def prompt(message=""):
    """Read a prompt and return an exit sentinel for exit, quit, or q."""
    try:
        response = input(message)
    except (EOFError, KeyboardInterrupt):
        return EXIT_PROMPT

    if response.strip().lower() in ("exit", "quit", "q"):
        return EXIT_PROMPT
    return response


def is_exit_response(response):
    return isinstance(response, ExitPrompt)


_PROMPT_SUPPRESSION_DEPTH = 0


@contextmanager
def capture_game_output():
    """Capture core game messages for in-UI reports instead of stdout."""
    global _PROMPT_SUPPRESSION_DEPTH
    buffer = io.StringIO()
    _PROMPT_SUPPRESSION_DEPTH += 1
    try:
        with redirect_stdout(buffer):
            yield buffer
    finally:
        _PROMPT_SUPPRESSION_DEPTH -= 1


def captured_lines(text: str) -> list[str]:
    return [line.rstrip() for line in str(text).splitlines() if line.strip()]


def press_enter(message="Press Enter to continue..."):
    if _PROMPT_SUPPRESSION_DEPTH:
        return
    prompt(message)


def shop_is_open():
    return shop_open


def open_shop():
    global shop_open
    if game_over or game_won:
        return False
    shop_open = True
    return True


def close_shop():
    global shop_open
    shop_open = False


def is_game_finished():
    return game_over or game_won


def block_if_game_finished():
    if not is_game_finished():
        return False
    print("The game is over. Start a new game from Settings.")
    press_enter()
    return True


def check_win_condition():
    global game_won

    if game_over or game_won or balance < WIN_TARGET_BALANCE:
        return False
    game_won = True
    close_shop()
    print(
        f"GOAL REACHED: ${balance:.2f} is at least "
        f"${WIN_TARGET_BALANCE:.2f}. You win!"
    )
    print("Start a new game from Settings to play again.")
    return True


def reset_game():
    """Start a fresh business in the current process."""
    global balance, cart, inventory, made_juices, juice_prices
    global staff_list, customer_list, month, turns_left_in_month, tax_rate
    global customer_arrival_in, shop_open, game_over, game_won
    global unlocked_juices, staff_supply_budget, auto_supply_spent
    global staff_earnings_since_payroll, monthly_revenue, monthly_ingredient_spend

    balance = STARTING_BALANCE
    cart = []
    inventory = []
    juice_prices.clear()
    juice_prices.update(DEFAULT_JUICE_PRICES)
    made_juices = {juice_name: 0 for juice_name in juice_recipes}
    staff_list = []
    customer_list = []
    month = 1
    turns_left_in_month = TURNS_PER_MONTH
    tax_rate = INITIAL_TAX_RATE
    customer_arrival_in = random.randint(CUSTOMER_ARRIVAL_MIN, CUSTOMER_ARRIVAL_MAX)
    shop_open = True
    game_over = False
    game_won = False
    unlocked_juices = list(STARTING_UNLOCKED_JUICES)
    staff_supply_budget = DEFAULT_STAFF_SUPPLY_BUDGET
    auto_supply_spent = 0.0
    staff_earnings_since_payroll = 0.0
    monthly_revenue = 0.0
    monthly_ingredient_spend = 0.0


# Read names.txt and return one randomly selected name.
def make_random_name():
    names_path = Path(__file__).resolve().parent / "names.txt"

    try:
        names = [
            line.strip()
            for line in names_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    except OSError as error:
        print(f"Could not read names.txt: {error}")
        return None

    if not names:
        print("names.txt is empty.")
        return None

    return random.choice(names)


def get_customer_patience_bonus(satisfaction):
    clamped = max(
        CUSTOMER_MIN_SATISFACTION,
        min(CUSTOMER_MAX_SATISFACTION, int(satisfaction)),
    )
    return (
        clamped - CUSTOMER_MIN_SATISFACTION
    ) // CUSTOMER_PATIENCE_BONUS_DIVISOR


def get_customer_max_price(customer):
    juice_name = customer.order.get("juice")
    default_price = DEFAULT_JUICE_PRICES.get(juice_name)
    if default_price is None:
        return 0.0
    satisfaction = max(
        CUSTOMER_MIN_SATISFACTION,
        min(CUSTOMER_MAX_SATISFACTION, int(customer.satisfaction)),
    )
    multiplier = 1.0 + satisfaction / CUSTOMER_PRICE_WILLINGNESS_DIVISOR
    return round(default_price * multiplier, 2)


def customer_accepts_price(customer):
    juice_name = customer.order.get("juice")
    current_price = juice_prices.get(juice_name)
    if current_price is None:
        return False
    return current_price <= get_customer_max_price(customer) + 1e-9


def unlock_juice(juice_name):
    if juice_name not in juice_recipes:
        return False
    if juice_name in unlocked_juices:
        return False
    unlocked_juices.append(juice_name)
    return True


def get_customer_order_juices(unlocked=None):
    source = unlocked_juices if unlocked is None else unlocked
    available = [
        juice_name
        for juice_name in source
        if juice_name in juice_recipes
    ]
    return available or list(STARTING_UNLOCKED_JUICES)


def get_customer_order_weights():
    # Recipes unlocked earlier stay more likely, so early juices anchor demand.
    juices = get_customer_order_juices()
    return list(range(len(juices), 0, -1))


def choose_customer_order_juice(unlocked=None):
    juices = get_customer_order_juices(unlocked)
    weights = list(range(len(juices), 0, -1))
    return random.choices(juices, weights=weights, k=1)[0]


# Generate a customer with a random name and satisfaction level.
def generate_random_customer():
    name = make_random_name()
    if name is None:
        return None

    juice_name = choose_customer_order_juice()
    quantity = random.randint(CUSTOMER_MIN_ORDER, CUSTOMER_MAX_ORDER)
    satisfaction = random.randint(
        CUSTOMER_MIN_SATISFACTION, CUSTOMER_MAX_SATISFACTION
    )
    patience = (
        random.randint(CUSTOMER_MIN_PATIENCE, CUSTOMER_MAX_PATIENCE)
        + get_customer_patience_bonus(satisfaction)
    )
    customer = Customer(
        name,
        satisfaction=satisfaction,
        order={"juice": juice_name, "quantity": quantity},
        patience=patience,
    )
    customer_list.append(customer)
    return customer


# Check whether the inventory can cover a batch of juice.
def can_craft(juice_name, quantity):
    recipe = juice_recipes.get(juice_name)
    if not recipe or quantity <= 0:
        return False

    available = Counter(inventory)
    return all(
        available[ingredient] >= amount * quantity
        for ingredient, amount in Counter(recipe).items()
    )


# List only the ingredients still missing for a batch of juice.
def get_missing_ingredients(juice_name, quantity):
    recipe_counts = Counter(juice_recipes.get(juice_name, []))
    available = Counter(inventory)
    missing = {}
    for ingredient, amount in recipe_counts.items():
        needed = amount * quantity
        if available[ingredient] < needed:
            missing[ingredient] = needed - available[ingredient]
    return missing


# Use a batch of ingredients to make juice in advance.
def craft_juice(juice_name, quantity):
    if not can_craft(juice_name, quantity):
        return False

    for ingredient, amount in Counter(juice_recipes[juice_name]).items():
        for _ in range(amount * quantity):
            inventory.remove(ingredient)
    made_juices[juice_name] += quantity
    unlock_juice(juice_name)
    return True


# Sell one customer's order from stock. Returns earnings, or None on failure.
def fill_customer_order(customer_index):
    global balance, monthly_revenue

    if is_game_finished() or not shop_open:
        return None
    if not 0 <= customer_index < len(customer_list):
        return None

    customer = customer_list[customer_index]
    order = customer.order
    juice_name = order["juice"]
    quantity = order["quantity"]
    if not customer_accepts_price(customer):
        return None
    if made_juices.get(juice_name, 0) < quantity:
        return None

    multiplier = get_cashier_sales_multiplier()
    earnings = juice_prices[juice_name] * quantity * multiplier
    made_juices[juice_name] -= quantity
    balance += earnings
    monthly_revenue += earnings
    customer_list.pop(customer_index)
    check_win_condition()
    return earnings


def get_remaining_supply_budget():
    return max(0.0, staff_supply_budget - auto_supply_spent)


def auto_buy_for_customer(chef, customer, missing_juice):
    global balance, monthly_ingredient_spend, auto_supply_spent

    request = build_purchase_request(customer, missing_juice)
    if request is None:
        return False
    signature = get_purchase_request_signature(request)
    if signature == chef.denied_request_signature:
        return False

    cost = float(request["cost"])
    if cost > balance or cost > get_remaining_supply_budget() + 1e-9:
        return False

    for ingredient, amount in request["ingredients"].items():
        inventory.extend([str(ingredient)] * int(amount))
    balance -= cost
    monthly_ingredient_spend += cost
    auto_supply_spent += cost
    if (
        chef.pending_request
        and chef.pending_request.get("signature") == signature
    ):
        chef.pending_request = None
    chef.log_activity(
        f"Auto-bought {request['description']} for ${cost:.2f}."
    )
    print(
        f"Chef {chef.return_name()} auto-bought "
        f"{request['description']} for ${cost:.2f}."
    )
    return True


# A chef prepares stock for the first waiting order it can supply.
def chef_prepare_one(chef):
    for customer in customer_list:
        if not customer_accepts_price(customer):
            continue
        order = customer.order
        juice_name = order["juice"]
        missing = order["quantity"] - made_juices.get(juice_name, 0)
        if missing <= 0:
            continue
        if not can_craft(juice_name, missing):
            if not auto_buy_for_customer(chef, customer, missing):
                continue
        if craft_juice(juice_name, missing):
            chef.log_activity(
                f"Prepared {missing} {juice_name} for {customer.return_name()}."
            )
            print(
                f"Chef {chef.return_name()} made {missing} "
                f"{juice_name}(s) for {customer.return_name()}."
            )
            return True
    return False


# A cashier fills the first waiting order that is in stock.
def cashier_serve_one(cashier):
    global staff_earnings_since_payroll

    for index, customer in enumerate(customer_list):
        order = customer.order
        if not customer_accepts_price(customer):
            continue
        if made_juices.get(order["juice"], 0) < order["quantity"]:
            continue
        earnings = fill_customer_order(index)
        if earnings is None:
            continue
        staff_earnings_since_payroll += earnings
        cashier.log_activity(
            f"Filled {customer.return_name()}'s order for ${earnings:.2f}."
        )
        print(
            f"Cashier {cashier.return_name()} filled "
            f"{customer.return_name()}'s order for ${earnings:.2f}."
        )
        return True
    return False


# Build the supply request for the missing part of a customer's order.
def build_purchase_request(customer, juice_quantity):
    order = customer.order
    missing = get_missing_ingredients(order["juice"], juice_quantity)
    if not missing:
        return None

    description = ", ".join(
        f"{ingredient.capitalize()} x{amount}"
        for ingredient, amount in missing.items()
    )
    cost = sum(
        shop_items[ingredient] * amount
        for ingredient, amount in missing.items()
    )
    return {
        "customer_name": customer.return_name(),
        "juice": order["juice"],
        "juice_quantity": juice_quantity,
        "ingredients": missing,
        "description": description,
        "cost": cost,
    }


def get_purchase_request_signature(request):
    ingredients = ";".join(
        f"{ingredient}:{amount}"
        for ingredient, amount in sorted(request["ingredients"].items())
    )
    return (
        f"{request['customer_name']}|{request['juice']}|"
        f"{request['juice_quantity']}|{ingredients}"
    )


# Create one supply request when a chef cannot prepare any waiting order.
def request_supplies_for_chef(chef):
    if chef.pending_request:
        return False

    for customer in customer_list:
        if not customer_accepts_price(customer):
            continue
        order = customer.order
        missing_juice = order["quantity"] - made_juices.get(order["juice"], 0)
        if missing_juice <= 0:
            continue

        request = build_purchase_request(customer, missing_juice)
        if request is None:
            continue

        signature = get_purchase_request_signature(request)
        request["signature"] = signature
        if signature == chef.denied_request_signature:
            return False
        if any(
            other.pending_request
            and other.pending_request.get("signature") == signature
            for other in staff_list
            if other is not chef
        ):
            return False

        chef.pending_request = request
        chef.log_activity(
            f"Requested {request['description']} for "
            f"{customer.return_name()}'s {missing_juice} "
            f"{request['juice']} (${request['cost']:.2f})."
        )
        print(
            f"{chef.return_name()} needs supplies for "
            f"{customer.return_name()}'s order. "
            "Review it in Staff > Staff Status."
        )
        return True
    return False


# Approve a pending purchase request and put the ingredients in inventory.
def approve_staff_request(staff):
    global balance, monthly_ingredient_spend

    request = staff.pending_request
    if not request:
        print(f"{staff.return_name()} has no pending purchase request.")
        return False

    cost = float(request["cost"])
    if cost > balance:
        print(
            f"Not enough money to approve this request. "
            f"Need ${cost:.2f}, have ${balance:.2f}."
        )
        return False

    for ingredient, amount in request["ingredients"].items():
        inventory.extend([str(ingredient)] * int(amount))
    balance -= cost
    monthly_ingredient_spend += cost
    staff.log_activity(
        f"Manager approved {request['description']} for ${cost:.2f}."
    )
    staff.pending_request = None
    staff.denied_request_signature = None
    print(
        f"Approved. Bought {request['description']} for ${cost:.2f}. "
        f"Balance: ${balance:.2f}."
    )
    return True


# Deny a request without buying anything; do not repeat it for the same order.
def deny_staff_request(staff):
    request = staff.pending_request
    if not request:
        print(f"{staff.return_name()} has no pending purchase request.")
        return False

    denied_signature = request.get("signature")
    if not isinstance(denied_signature, str) or not denied_signature:
        denied_signature = get_purchase_request_signature(request)
    staff.denied_request_signature = denied_signature
    staff.log_activity(
        f"Manager denied {request['description']} for ${request['cost']:.2f}."
    )
    staff.pending_request = None
    print(
        "Request denied. The chef will not ask again for this order "
        "unless it changes."
    )
    return True


# Drop requests whose customer left or whose order no longer needs them.
def cancel_stale_staff_requests():
    for staff in staff_list:
        request = staff.pending_request
        if not request:
            continue

        customer = next(
            (
                customer
                for customer in customer_list
                if customer.return_name() == request.get("customer_name")
            ),
            None,
        )
        if customer is None:
            reason = f"{request.get('customer_name', 'customer')} left"
        else:
            order = customer.order
            missing_juice = order["quantity"] - made_juices.get(order["juice"], 0)
            if missing_juice <= 0:
                reason = "the order is already in stock"
            else:
                current_request = build_purchase_request(customer, missing_juice)
                current_signature = (
                    get_purchase_request_signature(current_request)
                    if current_request
                    else None
                )
                if current_signature == request.get("signature"):
                    continue
                reason = "the order changed"

        staff.pending_request = None
        staff.log_activity(f"Request cancelled - {reason}.")


# Chefs with more worth recover faster between orders.
def get_staff_rest_time(staff):
    if isinstance(staff, Cashier):
        return CASHIER_REST_TURNS
    rest_time = staff.wait_time
    if isinstance(staff, Chef):
        reduction = int(float(staff["hourly_worth"]) // CHEF_WORTH_PER_REST_REDUCTION)
        rest_time = max(1, rest_time - reduction)
    return rest_time


# True when a chef can prepare or auto-buy for at least one waiting order.
def chef_can_prepare_any_order(chef):
    for customer in customer_list:
        if not customer_accepts_price(customer):
            continue
        order = customer.order
        missing = order["quantity"] - made_juices.get(order["juice"], 0)
        if missing <= 0:
            continue
        if can_craft(order["juice"], missing):
            return True
        request = build_purchase_request(customer, missing)
        if request is None:
            continue
        if get_purchase_request_signature(request) == chef.denied_request_signature:
            continue
        cost = float(request["cost"])
        if (
            cost <= balance
            and cost <= get_remaining_supply_budget() + 1e-9
        ):
            return True
    return False


# Every staff member acts once per turn, then rests for its effective rest time.
def staff_work():
    ordered_staff = sorted(
        list(staff_list),
        key=lambda staff: (
            0
            if isinstance(staff, Chef)
            else 1
            if isinstance(staff, Cashier)
            else 2
        ),
    )
    for staff in ordered_staff:
        if is_game_finished():
            break
        if staff.cooldown > 0:
            staff.cooldown -= 1
            continue

        if isinstance(staff, Chef):
            orders_per_turn = (
                EXPERT_CHEF_ORDERS_PER_TURN
                if staff.level >= 3
                else 1
            )
            worked = False
            for _ in range(orders_per_turn):
                if not chef_prepare_one(staff):
                    break
                worked = True
                if is_game_finished():
                    break
            # With a monthly auto-supply budget, blocked orders are skipped
            # automatically. Setting the budget to $0 switches to manual
            # purchase requests.
            if not worked and staff_supply_budget <= 0:
                request_supplies_for_chef(staff)
        elif isinstance(staff, Cashier):
            worked = cashier_serve_one(staff)
        else:
            worked = False

        if worked:
            staff.cooldown = get_staff_rest_time(staff)


# Explain what a staff member is doing so the player can act on it.
def get_staff_status(staff):
    if staff.pending_request:
        can_work_other_order = (
            isinstance(staff, Chef)
            and shop_open
            and staff.cooldown == 0
            and chef_can_prepare_any_order(staff)
        )
        if not can_work_other_order:
            request = staff.pending_request
            return (
                f"Waiting for approval - {request.get('description', 'supplies')} "
                f"(${float(request.get('cost', 0.0)):.2f})"
            )

    if not shop_open:
        return "Idle - shop closed"

    if staff.cooldown > 0:
        turn_word = "turn" if staff.cooldown == 1 else "turns"
        return f"Resting ({staff.cooldown} {turn_word})"

    acceptable_customers = [
        customer
        for customer in customer_list
        if customer_accepts_price(customer)
    ]
    if customer_list and not acceptable_customers:
        return "Idle - prices too high for waiting customers"

    if isinstance(staff, Chef):
        if not customer_list:
            return "Idle - no orders"
        pending = [
            customer
            for customer in acceptable_customers
            if made_juices.get(customer.order["juice"], 0)
            < customer.order["quantity"]
        ]
        if not pending:
            return "Idle - orders are already in stock"
        for customer in pending:
            order = customer.order
            missing = order["quantity"] - made_juices.get(order["juice"], 0)
            if can_craft(order["juice"], missing):
                return "Ready - can prepare juice"
            missing_request = build_purchase_request(customer, missing)
            if missing_request is None:
                continue
            if (
                get_purchase_request_signature(missing_request)
                == staff.denied_request_signature
            ):
                continue
            if (
                float(missing_request["cost"]) <= balance
                and float(missing_request["cost"])
                <= get_remaining_supply_budget() + 1e-9
            ):
                return "Ready - can auto-buy supplies"
        return "Blocked - missing ingredients"

    if isinstance(staff, Cashier):
        if not customer_list:
            return "Idle - no customers"
        if any(
            made_juices.get(customer.order["juice"], 0)
            >= customer.order["quantity"]
            for customer in acceptable_customers
        ):
            return "Ready - can fill an order"
        return "Waiting for juice stock"

    return "Idle"


def get_staff_summary():
    if not staff_list:
        return "no staff hired"

    statuses = [get_staff_status(staff) for staff in staff_list]
    ready = sum(1 for status in statuses if status.startswith("Ready"))
    resting = sum(1 for status in statuses if status.startswith("Resting"))
    waiting = sum(
        1 for status in statuses if status.startswith("Waiting for approval")
    )
    idle = len(statuses) - ready - resting - waiting
    summary = f"{ready} ready, {resting} resting"
    if waiting:
        summary += f", {waiting} waiting"
    return f"{summary}, {idle} idle"


# Customers who wait too long leave without buying.
def expire_impatient_customers():
    for customer in list(customer_list):
        customer.patience -= 1
        if customer.patience <= 0:
            customer_list.remove(customer)
            print(f"{customer.return_name()} got tired of waiting and left.")


# Run one turn of the shop, then advance the monthly clock.
def advance_world():
    if is_game_finished():
        return

    if shop_open:
        staff_work()
        if is_game_finished():
            return
        generate_customer_at_random_interval()
    # Time does not pause while the shop is closed: waiting customers lose
    # patience, stale requests are dropped, and the month clock keeps running.
    expire_impatient_customers()
    cancel_stale_staff_requests()
    tick_month_clock()


def tick_month_clock():
    global turns_left_in_month

    turns_left_in_month = max(0, turns_left_in_month - 1)
    if turns_left_in_month == 0:
        print("The month ended.")
        advance_month()


# ======================================================================
# Save and Load Functions
# ======================================================================
def get_save_path(slot_number):
    return SAVE_DIRECTORY / f"save{slot_number}.json"


# Count and neatly display the available ingredients.
def count_ingredients(items):
    ingredient_counts = Counter(items)

    print("Ingredients")
    print("-" * 30)
    if not ingredient_counts:
        print("No ingredients available.")
        return ingredient_counts

    for ingredient in shop_items:
        if ingredient in ingredient_counts:
            print(f"{ingredient.capitalize()} x{ingredient_counts[ingredient]}")

    return ingredient_counts


# Calculate staff salary and value using monthly hours.
def calculate_staff_salary(staff):
    return float(staff["hourly_cost"]) * STAFF_HOURS_PER_MONTH


def calculate_staff_monthly_worth(staff):
    return float(staff["hourly_worth"]) * STAFF_HOURS_PER_MONTH


def calculate_staff_net_worth(staff):
    return calculate_staff_monthly_worth(staff) - calculate_staff_salary(staff)


def get_cashier_sales_multiplier():
    # Cashiers upsell: 50 worth points adds 1.0x to the sales multiplier
    # (one cashier is worth 10, so it adds 0.20x), capped at 2.0x total.
    cashier_worth = sum(
        float(staff["hourly_worth"])
        for staff in staff_list
        if staff.get("role") == "Cashier"
    )
    return min(
        MAX_CASHIER_MULTIPLIER,
        1.0 + (cashier_worth / CASHIER_WORTH_PER_BONUS),
    )


# Format a juice recipe for display.
def format_recipe(recipe):
    recipe_counts = Counter(recipe)
    return ", ".join(
        f"{ingredient.capitalize()} x{recipe_counts[ingredient]}"
        for ingredient in shop_items
        if ingredient in recipe_counts
    )


# Ingredient cost and profit for one unit at the current retail price.
def get_juice_unit_cost(juice_name):
    return sum(shop_items[ingredient] for ingredient in juice_recipes[juice_name])


def get_juice_unit_profit(juice_name, price=None):
    selling_price = juice_prices[juice_name] if price is None else price
    return selling_price - get_juice_unit_cost(juice_name)


# Calculate the maximum amount of juice that can be made.
def get_max_juice_amount(recipe, ingredient_counts):
    recipe_counts = Counter(recipe)
    if not recipe_counts:
        return 0

    return min(
        ingredient_counts.get(ingredient, 0) // needed
        for ingredient, needed in recipe_counts.items()
    )


# Remove the ingredients used to make a juice.
def remove_recipe_ingredients(recipe, amount, items):
    recipe_counts = Counter(recipe)
    for ingredient, needed in recipe_counts.items():
        for _ in range(needed * amount):
            items.remove(ingredient)


# Save the current game state to a JSON file.
def save_game(slot_number):
    save_data = {
        "version": SAVE_VERSION,
        "balance": balance,
        "cart": cart,
        "inventory": inventory,
        "made_juices": made_juices,
        "juice_prices": juice_prices,
        "staff_list": [staff.to_dict() for staff in staff_list],
        "customer_list": [customer.to_dict() for customer in customer_list],
        "month": month,
        "turns_left_in_month": turns_left_in_month,
        "tax_rate": tax_rate,
        "customer_arrival_in": customer_arrival_in,
        "shop_open": shop_open,
        "game_over": game_over,
        "game_won": game_won,
        "unlocked_juices": unlocked_juices,
        "staff_supply_budget": staff_supply_budget,
        "auto_supply_spent": auto_supply_spent,
        "staff_earnings_since_payroll": staff_earnings_since_payroll,
        "monthly_revenue": monthly_revenue,
        "monthly_ingredient_spend": monthly_ingredient_spend,
    }

    try:
        with get_save_path(slot_number).open("w", encoding="utf-8") as save_file:
            json.dump(save_data, save_file, indent=4)
        return True
    except OSError as error:
        print(f"Could not save game: {error}")
        return False


# Load a saved game state from a JSON file.
def load_game(slot_number):
    global balance, cart, inventory, made_juices, juice_prices
    global staff_list, customer_list
    global month, turns_left_in_month, tax_rate, customer_arrival_in, shop_open
    global game_over, game_won, unlocked_juices, staff_supply_budget
    global auto_supply_spent, staff_earnings_since_payroll
    global monthly_revenue, monthly_ingredient_spend

    save_path = get_save_path(slot_number)
    if not save_path.exists():
        print("That save slot is empty.")
        return False

    try:
        with save_path.open("r", encoding="utf-8") as save_file:
            save_data = json.load(save_file)

        if not isinstance(save_data, dict):
            raise ValueError("Save file has an invalid format")

        version = int(save_data.get("version", 0))
        if version > SAVE_VERSION:
            print(
                f"Warning: this save is version {version}, but the game only "
                f"supports version {SAVE_VERSION}. Loading anyway."
            )

        loaded_balance = float(save_data["balance"])
        if not math.isfinite(loaded_balance):
            raise ValueError("Save balance must be finite")
        loaded_balance = max(0.0, loaded_balance)
        loaded_game_over = bool(save_data.get("game_over", False))
        loaded_game_won = (
            bool(save_data.get("game_won", False)) and not loaded_game_over
        )
        loaded_shop_open = (
            bool(save_data.get("shop_open", True))
            and not loaded_game_over
            and not loaded_game_won
        )
        loaded_cart = list(save_data.get("cart", []))
        loaded_inventory = list(save_data.get("inventory", []))
        raw_made_juices = save_data.get("made_juices", {})
        if not isinstance(raw_made_juices, dict):
            raw_made_juices = {}
        loaded_made_juices = {
            juice_name: int(raw_made_juices.get(juice_name, 0))
            for juice_name in juice_recipes
        }

        raw_unlocked = save_data.get("unlocked_juices")
        if isinstance(raw_unlocked, list):
            loaded_unlocked = []
            for juice_name in raw_unlocked:
                if (
                    juice_name in juice_recipes
                    and juice_name not in loaded_unlocked
                ):
                    loaded_unlocked.append(juice_name)
            if not loaded_unlocked:
                loaded_unlocked = list(STARTING_UNLOCKED_JUICES)
        else:
            # Pre-v5 saves had no unlock tracking and allowed every recipe.
            loaded_unlocked = list(juice_recipes)

        # v5 introduced auto-supply. Older saves used manual purchase requests,
        # so keep them in manual mode instead of silently auto-spending.
        default_budget = (
            DEFAULT_STAFF_SUPPLY_BUDGET if version >= SAVE_VERSION else 0.0
        )
        try:
            loaded_budget = float(
                save_data.get("staff_supply_budget", default_budget)
            )
        except (TypeError, ValueError):
            loaded_budget = default_budget
        if not math.isfinite(loaded_budget):
            loaded_budget = default_budget
        loaded_staff_supply_budget = max(
            0.0, min(MAX_STAFF_SUPPLY_BUDGET, round(loaded_budget, 2))
        )

        try:
            loaded_auto_spent = float(save_data.get("auto_supply_spent", 0.0))
        except (TypeError, ValueError):
            loaded_auto_spent = 0.0
        if not math.isfinite(loaded_auto_spent):
            loaded_auto_spent = 0.0
        loaded_auto_supply_spent = max(0.0, round(loaded_auto_spent, 2))

        raw_prices = save_data.get("juice_prices", {})
        if not isinstance(raw_prices, dict):
            raw_prices = {}
        loaded_juice_prices = {}
        for juice_name in juice_recipes:
            default_price = DEFAULT_JUICE_PRICES[juice_name]
            raw_price = raw_prices.get(juice_name, default_price)
            try:
                price = float(raw_price)
            except (TypeError, ValueError):
                price = default_price
            if not math.isfinite(price):
                price = default_price
            loaded_juice_prices[juice_name] = round(
                max(
                    MIN_JUICE_PRICE,
                    min(get_max_juice_price(juice_name), price),
                ),
                2,
            )

        raw_staff = save_data.get("staff_list", [])
        if not isinstance(raw_staff, list):
            raw_staff = []
        loaded_staff = [
            Staff.from_dict(staff_data)
            if isinstance(staff_data, dict)
            else Staff.from_dict({"name": str(staff_data)})
            for staff_data in raw_staff
        ]

        raw_customers = save_data.get("customer_list", [])
        if not isinstance(raw_customers, list):
            raw_customers = []
        loaded_customers = []
        for customer_data in raw_customers:
            normalized_customer = (
                dict(customer_data)
                if isinstance(customer_data, dict)
                else {"name": str(customer_data)}
            )
            if not normalized_customer.get("order"):
                normalized_customer["order"] = {
                    "juice": choose_customer_order_juice(loaded_unlocked),
                    "quantity": random.randint(
                        CUSTOMER_MIN_ORDER, CUSTOMER_MAX_ORDER
                    ),
                }
            loaded_customers.append(Customer.from_dict(normalized_customer))

        loaded_month = int(save_data.get("month", 1))
        loaded_turns_left = max(
            1,
            min(
                TURNS_PER_MONTH,
                int(save_data.get("turns_left_in_month", TURNS_PER_MONTH)),
            ),
        )
        loaded_tax_rate = float(save_data.get("tax_rate", INITIAL_TAX_RATE))
        if not math.isfinite(loaded_tax_rate):
            loaded_tax_rate = INITIAL_TAX_RATE
        loaded_tax_rate = min(
            MAX_TAX_RATE,
            max(0.0, loaded_tax_rate),
        )
        loaded_customer_arrival_in = int(
            save_data.get(
                "customer_arrival_in",
                random.randint(CUSTOMER_ARRIVAL_MIN, CUSTOMER_ARRIVAL_MAX),
            )
        )
        loaded_staff_earnings = max(
            0.0, float(save_data.get("staff_earnings_since_payroll", 0.0))
        )
        loaded_monthly_revenue = max(
            0.0, float(save_data.get("monthly_revenue", 0.0))
        )
        loaded_monthly_ingredient_spend = max(
            0.0, float(save_data.get("monthly_ingredient_spend", 0.0))
        )
        if not math.isfinite(loaded_monthly_revenue):
            loaded_monthly_revenue = 0.0
        if not math.isfinite(loaded_monthly_ingredient_spend):
            loaded_monthly_ingredient_spend = 0.0
        if not math.isfinite(loaded_staff_earnings):
            loaded_staff_earnings = 0.0

        # Commit only after every field has been parsed and validated.
        balance = loaded_balance
        cart = loaded_cart
        inventory = loaded_inventory
        made_juices = loaded_made_juices
        juice_prices.clear()
        juice_prices.update(loaded_juice_prices)
        staff_list = loaded_staff
        customer_list = loaded_customers
        month = loaded_month
        turns_left_in_month = loaded_turns_left
        tax_rate = loaded_tax_rate
        customer_arrival_in = loaded_customer_arrival_in
        shop_open = loaded_shop_open
        game_over = loaded_game_over
        game_won = loaded_game_won
        unlocked_juices = loaded_unlocked
        staff_supply_budget = loaded_staff_supply_budget
        auto_supply_spent = loaded_auto_supply_spent
        staff_earnings_since_payroll = loaded_staff_earnings
        monthly_revenue = loaded_monthly_revenue
        monthly_ingredient_spend = loaded_monthly_ingredient_spend

        check_win_condition()
        return True
    except (
        OSError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ) as error:
        print(f"Could not load save: {error}")
        return False


def choose_save_slot(action):
    print("Saves")
    print("-" * 30)

    for slot_number in range(1, 4):
        status = "Saved" if get_save_path(slot_number).exists() else "Empty"
        print(f"{slot_number}. Save Slot {slot_number} - {status}")

    choice = prompt(f"Choose a slot to {action} or enter 'back': ").strip().lower()
    if is_exit_response(choice) or choice == "back":
        return

    if not choice.isdigit() or int(choice) not in (1, 2, 3):
        print("Invalid save slot.")
        press_enter()
        return

    slot_number = int(choice)
    if action == "save":
        if save_game(slot_number):
            print(f"Saved game to Save Slot {slot_number}.")
    elif load_game(slot_number):
        print(f"Loaded Save Slot {slot_number}. Your balance is ${balance:.2f}.")

    press_enter()


# ======================================================================
# Input and Display Helpers
# ======================================================================
def get_positive_quantity(message):
    while True:
        value = prompt(message).strip()
        if is_exit_response(value):
            return EXIT_PROMPT
        if not value.isdigit():
            print("Please enter a whole number.")
            continue

        quantity = int(value)
        if quantity < 1:
            print("Please enter at least 1.")
            continue

        return quantity


def get_positive_price(message, minimum=MIN_JUICE_PRICE, maximum=None):
    while True:
        value = prompt(message).strip()
        if is_exit_response(value):
            return EXIT_PROMPT
        try:
            price = float(value)
        except ValueError:
            print("Please enter a valid price.")
            continue

        if not math.isfinite(price):
            print("Please enter a finite price.")
            continue
        if price < minimum:
            print(f"Price must be at least ${minimum:.2f}.")
            continue
        if maximum is not None and price > maximum:
            print(f"Price cannot be more than ${maximum:.2f}.")
            continue

        return round(price, 2)


def get_staff_hourly_cost(message, minimum):
    while True:
        value = prompt(message).strip()
        if is_exit_response(value):
            return EXIT_PROMPT
        try:
            hourly_cost = float(value)
        except ValueError:
            print("Please enter a valid hourly pay.")
            continue

        if not math.isfinite(hourly_cost):
            print("Please enter a finite hourly pay.")
            continue
        if hourly_cost < minimum:
            print(
                f"Minimum hourly pay for this role is ${minimum:.2f} "
                f"(${minimum * STAFF_HOURS_PER_MONTH:.2f}/month)."
            )
            continue
        return round(hourly_cost, 2)


def get_supply_budget(message):
    while True:
        value = prompt(message).strip()
        if is_exit_response(value):
            return EXIT_PROMPT
        try:
            budget = float(value)
        except ValueError:
            print("Please enter a valid budget.")
            continue
        if not math.isfinite(budget):
            print("Please enter a finite budget.")
            continue
        if budget < 0:
            print("Budget cannot be negative.")
            continue
        if budget > MAX_STAFF_SUPPLY_BUDGET:
            print(
                f"Budget cannot be more than "
                f"${MAX_STAFF_SUPPLY_BUDGET:.2f}."
            )
            continue
        return round(budget, 2)


def get_cart_total():
    return sum(shop_items[item] for item in cart)


def get_juice_choice(message):
    juice_names = list(juice_recipes)

    choice = prompt(message).strip()
    if is_exit_response(choice):
        return EXIT_PROMPT
    if choice.isdigit():
        juice_index = int(choice) - 1
        if 0 <= juice_index < len(juice_names):
            return juice_names[juice_index]

    choice = choice.lower()
    if choice in juice_recipes:
        return choice

    return None


# ======================================================================
# Menu and Feature Functions
# ======================================================================
# Compact live snapshot shown at the top of every interactive tab.
def print_status_bar():
    parts = [
        f"Balance ${balance:.2f}",
        f"Month {month}",
        f"Turns {turns_left_in_month}/{TURNS_PER_MONTH}",
        f"Shop {'OPEN' if shop_is_open() else 'CLOSED'}",
    ]
    if game_over:
        parts.append("BANKRUPT")
    if game_won:
        parts.append("GOAL REACHED")
    if staff_list:
        parts.append(f"Staff {get_staff_summary()}")
    parts.append(f"Customers {len(customer_list)}")
    print(" | ".join(parts))

    pending_requests = sum(1 for staff in staff_list if staff.pending_request)
    if pending_requests:
        print(f"Pending staff purchase requests: {pending_requests}")


def show_main_menu():
    print("You selected Main Menu.")
    print(f"Your balance is: ${balance:.2f}")
    print(f"Shop Status: {'OPEN' if shop_is_open() else 'CLOSED'}")
    print(f"Month: {month} ({turns_left_in_month} of {TURNS_PER_MONTH} turns left)")
    print(f"Goal: reach ${WIN_TARGET_BALANCE:.2f} (balance ${balance:.2f})")
    print(f"Tax rate: {tax_rate * 100:.2f}% (max {MAX_TAX_RATE * 100:.2f}%)")
    print(
        f"Month so far: Revenue ${monthly_revenue:.2f} | "
        f"Ingredients ${monthly_ingredient_spend:.2f}"
    )
    print(
        f"Unlocked juices: "
        f"{', '.join(juice.title() for juice in get_customer_order_juices())}"
    )
    print(
        f"Auto-supply budget: ${auto_supply_spent:.2f}/"
        f"${staff_supply_budget:.2f} used this month"
    )
    if game_over:
        print("Status: BANKRUPT - start a new game from Settings.")
    if game_won:
        print("Status: GOAL REACHED - start a new game from Settings to play again.")

    if inventory:
        print("\nIngredients")
        print("-" * 30)
        for ingredient, amount in Counter(inventory).items():
            print(f"{ingredient.capitalize()} x{amount}")

    if any(made_juices.values()):
        print("\nMade Juice")
        print("-" * 30)
        for juice_name, amount in made_juices.items():
            if amount > 0:
                print(f"{juice_name.title()} x{amount}")

    if not inventory and not any(made_juices.values()):
        print("You have no ingredients or made juice.")

    print("\nJuice Prices")
    print("-" * 30)
    for juice_name in juice_recipes:
        print(
            f"{juice_name.title()} - ${juice_prices[juice_name]:.2f} - "
            f"Profit ${get_juice_unit_profit(juice_name):.2f}/unit"
        )

    print(f"\nStaff: {len(staff_list)} ({get_staff_summary()})")
    cashier_multiplier = get_cashier_sales_multiplier()
    if cashier_multiplier > 1.0:
        print(f"Cashier sales boost: {cashier_multiplier:.2f}x")
    print(f"Customers: {len(customer_list)}")


# Display and optionally check out the shopping cart.
def show_cart():
    global balance, monthly_ingredient_spend

    clear()
    print("SuperCart - Cart")
    print("-" * 30)

    if not cart:
        print("Your cart is empty.")
        press_enter()
        return False

    cart_counts = Counter(cart)
    cart_total = 0.00
    for item in shop_items:
        if item in cart_counts:
            quantity = cart_counts[item]
            item_total = shop_items[item] * quantity
            cart_total += item_total
            print(f"{item.capitalize()} x{quantity} - ${item_total:.2f}")

    print("-" * 30)
    print(f"Cart total: ${cart_total:.2f}")
    print(f"Post-checkout balance: ${balance - cart_total:.2f}")

    checkout = prompt("Would you like to check out? (yes/no): ").strip().lower()
    if checkout not in ("yes", "y"):
        return False

    if cart_total > balance:
        print("Insufficient funds for checkout.")
        press_enter()
        return False

    balance = balance - cart_total
    monthly_ingredient_spend += cart_total
    inventory.extend(cart)
    cart.clear()
    print(f"Checkout complete! Your balance is now ${balance:.2f}.")
    press_enter("Press Enter to return to the main menu...")
    return True


# Keep the user shopping until they choose to exit.
def buy_items():
    while True:
        clear()
        print("SuperCart - Shop")
        print("-" * 30)

        cart_total = get_cart_total()
        print(f"Current balance: ${balance:.2f}")
        print(f"Cart total: ${cart_total:.2f}")
        print(f"Post-checkout balance: ${balance - cart_total:.2f}")
        print("-" * 30)

        for item, price in shop_items.items():
            print(f"{item.capitalize()}: ${price:.2f}")

        item = prompt("Enter an item to add to cart or 'exit': ").strip().lower()
        if item == "exit":
            print("You stopped shopping.")
            return

        price = shop_items.get(item)
        if price is None:
            print("Item not found.")
            press_enter()
            continue

        quantity = get_positive_quantity(f"How many {item}s do you want? ")
        if is_exit_response(quantity):
            print("You stopped shopping.")
            return
        total_cost = price * quantity # type: ignore

        if get_cart_total() + total_cost > balance:
            print(
                f"Insufficient funds. Your cart would cost "
                f"${get_cart_total() + total_cost:.2f}."
            )
            press_enter()
            continue

        cart.extend([item] * quantity) # type: ignore
        print(f"Added {quantity} {item}(s) to the cart for ${total_cost:.2f}.")
        print(f"Post-checkout balance: ${balance - get_cart_total():.2f}")
        press_enter("Press Enter to continue shopping...")


# Display and manage the SuperCart menu.
def supercart():
    if block_if_game_finished():
        return
    print("You selected SuperCart.")

    while True:
        clear()
        print_status_bar()
        command = prompt(
            "Select an option:\n1. Buy\n2. View Cart\n3. Exit SuperCart\n> "
        ).strip()

        if is_exit_response(command):
            print("Returning to the main menu.")
            break

        if command == "1":
            buy_items()
        elif command == "2":
            if show_cart():
                break
        elif command == "3":
            print("Returning to the main menu.")
            press_enter()
            break
        else:
            print("Invalid selection.")
            press_enter()


# Display recipes and let the player make juice.
def make_juice():
    if block_if_game_finished():
        return
    print("You selected Make Juice.")

    while True:
        clear()
        print_status_bar()
        if not inventory:
            print("Your ingredients are empty. Please buy ingredients in SuperCart first.")
            press_enter("Press Enter to return to the main menu...")
            break

        print("=" * 30)
        ingredient_counts = count_ingredients(inventory)

        print("\nJuices")
        print("-" * 30)
        juice_names = list(juice_recipes)
        for index, juice_name in enumerate(juice_names, start=1):
            recipe_text = format_recipe(juice_recipes[juice_name])
            unit_cost = get_juice_unit_cost(juice_name)
            unit_profit = get_juice_unit_profit(juice_name)
            print(
                f"{index}. {juice_name.title()} - {recipe_text} | "
                f"Cost ${unit_cost:.2f} | "
                f"Price ${juice_prices[juice_name]:.2f} | "
                f"Profit ${unit_profit:.2f}"
            )

        selected_juice = get_juice_choice(
            "\nWhat juice do you want to make? Enter a name or number: "
        )
        if is_exit_response(selected_juice):
            print("Returning to the main menu.")
            break
        if selected_juice is None:
            print("That juice is not available.")
            press_enter()
            continue

        max_amount = get_max_juice_amount(
            juice_recipes[selected_juice], ingredient_counts
        )
        print(f"\nYou can make a maximum of {max_amount} {selected_juice}.")

        exit_requested = False
        if max_amount == 0:
            print("You do not have enough ingredients for that juice.")
        else:
            exit_requested = False
            while True:
                amount = get_positive_quantity("How many do you want to make? ")
                if is_exit_response(amount):
                    print("Returning to the main menu.")
                    exit_requested = True
                    break
                if amount > max_amount: # type: ignore
                    print(f"You can only make {max_amount}; enter a smaller amount.")
                    continue

                remove_recipe_ingredients(
                    juice_recipes[selected_juice], amount, inventory
                )
                made_juices[selected_juice] += amount # type: ignore
                unlock_juice(selected_juice)
                print(f"Made {amount} {selected_juice}(s)!")
                break

        if exit_requested:
            break

        make_more = prompt("\nDo you want to make more juice? (yes/no): ").strip().lower()
        if is_exit_response(make_more):
            print("Returning to the main menu.")
            break
        if make_more not in ("yes", "y"):
            print("Returning to the main menu.")
            press_enter()
            break


# Set retail prices or sell made juice wholesale.
def sell_juice():
    global balance, monthly_revenue

    if block_if_game_finished():
        return
    print("You selected Sell.")
    while True:
        clear()
        print_status_bar()
        selection = prompt(
            "Select an option:\n"
            "1. Wholesale Juice (50% of retail)\n"
            "2. Set Juice Prices\n"
            "3. Exit\n> "
        ).strip()

        if is_exit_response(selection):
            print("Returning to the main menu.")
            press_enter()
            break

        if selection == "1":
            if not shop_is_open():
                print(
                    "The shop is closed. Open it in Settings before selling "
                    "wholesale."
                )
                press_enter()
                continue
            if not any(made_juices.values()):
                print("You do not have any made juice to sell.")
                press_enter()
                continue

            juice_names = list(juice_recipes)
            for index, juice_name in enumerate(juice_names, start=1):
                wholesale_price = (
                    juice_prices[juice_name] * WHOLESALE_PRICE_RATE
                )
                print(
                    f"{index}. {juice_name.title()} - "
                    f"Wholesale ${wholesale_price:.2f}/unit - "
                    f"Stock x{made_juices[juice_name]}"
                )

            selected_juice = get_juice_choice(
                "\nWhat juice do you want to sell? Enter a name or number: "
            )
            if is_exit_response(selected_juice):
                print("Cancelled. Returning to the main menu.")
                press_enter()
                break
            if selected_juice is None:
                print("That juice is not available.")
                press_enter()
                continue

            available = made_juices[selected_juice]
            if available == 0:
                print(f"You have no {selected_juice} in stock.")
                press_enter()
                continue

            amount = get_positive_quantity(
                f"How many {selected_juice}(s) do you want to sell? (Stock x{available}): "
            )
            if is_exit_response(amount):
                print("Cancelled. Returning to the main menu.")
                press_enter()
                break
            if amount > available: # type: ignore
                print(f"You only have {available} {selected_juice}(s) in stock.")
                press_enter()
                continue

            wholesale_unit_price = (
                juice_prices[selected_juice] * WHOLESALE_PRICE_RATE
            )
            total_earnings = round(wholesale_unit_price * amount, 2) # type: ignore
            made_juices[selected_juice] -= amount # type: ignore
            balance += total_earnings
            monthly_revenue += total_earnings
            print(
                f"Sold {amount} {selected_juice}(s) wholesale for "
                f"${total_earnings:.2f} "
                f"(50% of retail; no cashier boost). "
                f"Your new balance is ${balance:.2f}."
            )
            check_win_condition()
            print("Wholesale sale ends the turn; returning to the main menu.")
            press_enter()
            break

        elif selection == "2":
            juice_names = list(juice_recipes)
            for index, juice_name in enumerate(juice_names, start=1):
                print(
                    f"{index}. {juice_name.title()} - "
                    f"Price ${juice_prices[juice_name]:.2f} - "
                    f"Max ${get_max_juice_price(juice_name):.2f} - "
                    f"Cost ${get_juice_unit_cost(juice_name):.2f} - "
                    f"Profit ${get_juice_unit_profit(juice_name):.2f}/unit"
                )

            selected_juice = get_juice_choice(
                "\nChoose a juice to update: "
            )
            if is_exit_response(selected_juice):
                print("Cancelled. Returning to the main menu.")
                press_enter()
                break
            if selected_juice is None:
                print("That juice is not available.")
                press_enter()
                continue

            new_price = get_positive_price(
                f"Enter the new retail price for {selected_juice} "
                f"(${MIN_JUICE_PRICE:.2f}-${get_max_juice_price(selected_juice):.2f}): $",
                maximum=get_max_juice_price(selected_juice),
            )
            if is_exit_response(new_price):
                print("Cancelled. Returning to the main menu.")
                press_enter()
                break
            juice_prices[selected_juice] = new_price # type: ignore
            unit_profit = get_juice_unit_profit(selected_juice)
            print(
                f"Set {selected_juice} price to ${new_price:.2f}. "
                f"Profit is now ${unit_profit:.2f}/unit."
            )
            if unit_profit <= 0:
                print("Warning: this price does not cover ingredient costs.")
            highest_willingness = round(
                DEFAULT_JUICE_PRICES[selected_juice]
                * (1 + CUSTOMER_MAX_SATISFACTION / CUSTOMER_PRICE_WILLINGNESS_DIVISOR),
                2,
            )
            print(
                f"Customers will pay up to ${highest_willingness:.2f} "
                f"for {selected_juice}."
            )
            if new_price > highest_willingness:
                print(
                    "Warning: no customer will pay this price. "
                    "Lower it to make sales."
                )
            press_enter()

        elif selection == "3":
            print("Returning to the main menu.")
            press_enter()
            break
        else:
            print("Invalid selection.")
            press_enter()


# Display the dedicated save and load menu.
def save_tab():
    print("You selected Saves.")

    while True:
        clear()
        print_status_bar()
        command = prompt(
            "Select an option:\n1. Save Game\n2. Load Game\n3. Exit\n> "
        ).strip()

        if is_exit_response(command):
            print("Returning to the main menu.")
            press_enter()
            break

        if command == "1":
            clear()
            choose_save_slot("save")
        elif command == "2":
            clear()
            choose_save_slot("load")
        elif command == "3":
            print("Returning to the main menu.")
            press_enter()
            break
        else:
            print("Invalid selection.")
            press_enter()

# Print every staff member with their current activity.
def print_staff_roster():
    print("Staff Members:")
    for index, staff in enumerate(staff_list, start=1):
        print(
            f"{index}. {staff['name']} - {staff['role']} - "
            f"Status: {get_staff_status(staff)} - "
            f"Cost ${staff['hourly_cost']:.2f}/h - "
            f"Worth ${staff['hourly_worth']:.2f}/h - "
            f"Salary ${staff['salary']:.2f}/month - "
            f"Level {staff.return_level()} - "
            f"Rest {get_staff_rest_time(staff)} turns - "
            f"Net Worth ${calculate_staff_net_worth(staff):.2f}/month"
        )


def print_staff_overall_status():
    print("Staff Status - Overall")
    print("-" * 30)
    print(
        f"Auto-supply budget: ${auto_supply_spent:.2f}/"
        f"${staff_supply_budget:.2f} used this month"
    )
    if not staff_list:
        print("No staff hired.")
        return

    pending_count = 0
    for index, staff in enumerate(staff_list, start=1):
        print(
            f"{index}. {staff['name']} - {staff['role']} - "
            f"{get_staff_status(staff)}"
        )
        if staff.pending_request:
            pending_count += 1

    print(f"\nSummary: {get_staff_summary()}")
    print(f"Pending purchase requests: {pending_count}")


def print_staff_employee_status(staff):
    print(f"Staff Status - {staff['name']}")
    print("-" * 30)
    print(f"Role: {staff['role']}")
    print(f"Level: {staff.return_level()}")
    print(f"Status: {get_staff_status(staff)}")
    print(f"Rest time: {get_staff_rest_time(staff)} turns")
    print(f"Salary: ${staff['salary']:.2f}/month")
    print(f"Hourly cost: ${staff['hourly_cost']:.2f}")
    print(f"Hourly worth: ${staff['hourly_worth']:.2f}")
    print(f"Net worth: ${calculate_staff_net_worth(staff):.2f}/month")
    if isinstance(staff, Chef):
        orders_per_turn = (
            EXPERT_CHEF_ORDERS_PER_TURN if staff.level >= 3 else 1
        )
        print(f"Orders per turn: {orders_per_turn}")
        print(
            f"Auto-supply budget: ${auto_supply_spent:.2f}/"
            f"${staff_supply_budget:.2f} used this month"
        )

    request = staff.pending_request
    if request:
        print(
            f"\nPending request: {request.get('description', 'supplies')} "
            f"for {request.get('customer_name', 'a customer')}'s "
            f"{request.get('juice_quantity', 0)} {request.get('juice', 'juice')} "
            f"- ${float(request.get('cost', 0.0)):.2f}"
        )
        print("Use Review Purchase Requests to approve or deny it.")
    else:
        print("\nPending request: none")

    print("\nRecent activity:")
    if not staff.activity_log:
        print("  No recorded activity yet.")
    else:
        for entry in staff.activity_log:
            print(f"  - {entry}")


def review_staff_requests():
    pending_staff = [staff for staff in staff_list if staff.pending_request]
    if not pending_staff:
        print("No pending purchase requests.")
        press_enter()
        return

    print("Pending Purchase Requests")
    print("-" * 30)
    for index, staff in enumerate(pending_staff, start=1):
        request = staff.pending_request
        if not request:
            continue
        print(
            f"{index}. {staff['name']} ({staff['role']}) - "
            f"{request.get('description', 'supplies')} for "
            f"{request.get('customer_name', 'a customer')} "
            f"(${float(request.get('cost', 0.0)):.2f})"
        )

    choice = prompt("Choose a request to review or enter 'back': ").strip()
    if is_exit_response(choice) or choice.lower() == "back":
        return
    if not choice.isdigit() or int(choice) not in range(1, len(pending_staff) + 1):
        print("Invalid request.")
        press_enter()
        return

    staff = pending_staff[int(choice) - 1]
    request = staff.pending_request
    if not request:
        print("That request is no longer pending.")
        press_enter()
        return
    print(
        f"\n{staff['name']} needs {request.get('description', 'supplies')} "
        f"for {request.get('customer_name', 'a customer')}'s "
        f"{request.get('juice_quantity', 0)} {request.get('juice', 'juice')}."
    )
    print(f"Cost: ${float(request.get('cost', 0.0)):.2f}")

    action = prompt(
        "Select an option:\n1. Approve\n2. Deny\n3. Back\n> "
    ).strip()
    if is_exit_response(action) or action == "3":
        return

    if action == "1":
        approve_staff_request(staff)
    elif action == "2":
        deny_staff_request(staff)
    else:
        print("Invalid selection.")
        press_enter()
        return
    press_enter()

    # Redraw the roster so the decision is reflected immediately.
    print_staff_overall_status()


def staff_status_tab():
    while True:
        clear()
        print_status_bar()
        print("Staff Status")
        print("-" * 30)
        print("1. Overall Status")
        print("2. Employee Detail")
        print("3. Review Purchase Requests")
        print("4. Back")
        print(
            f"Auto-supply budget: ${auto_supply_spent:.2f}/"
            f"${staff_supply_budget:.2f} used this month"
        )

        choice = prompt("> ").strip()
        if is_exit_response(choice) or choice == "4":
            print("Returning to the Staff menu.")
            break

        if choice == "1":
            print_staff_overall_status()
            press_enter()
        elif choice == "2":
            if not staff_list:
                print("No staff hired.")
                press_enter()
                continue

            for index, staff in enumerate(staff_list, start=1):
                print(
                    f"{index}. {staff['name']} - {staff['role']} - "
                    f"{get_staff_status(staff)}"
                )
            staff_choice = prompt("Choose an employee: ").strip()
            if is_exit_response(staff_choice):
                print("Returning to the Staff menu.")
                break
            if staff_choice.lower() == "back":
                continue
            if not staff_choice.isdigit() or int(staff_choice) not in range(
                1, len(staff_list) + 1
            ):
                print("Invalid employee.")
                press_enter()
                continue

            print_staff_employee_status(staff_list[int(staff_choice) - 1])
            press_enter()
        elif choice == "3":
            review_staff_requests()
        else:
            print("Invalid selection.")
            press_enter()


# Edit, hire, and fire staff.
def staff_tab():
    global balance, staff_supply_budget

    if block_if_game_finished():
        return
    print("You selected Staff.")
    while True:
        clear()
        print_status_bar()
        selection = prompt(
            "Select an option:\n"
            "1. Hire Staff\n"
            "2. Edit Staff Pay\n"
            "3. Fire Staff\n"
            "4. View Staff\n"
            "5. Staff Status\n"
            "6. Set Auto-Supply Budget\n"
            "7. Exit\n> "
        ).strip()

        if is_exit_response(selection):
            print("Returning to the main menu.")
            press_enter()
            break

        if selection == "6":
            print(
                f"Auto-supply budget: ${auto_supply_spent:.2f}/"
                f"${staff_supply_budget:.2f} used this month."
            )
            print(
                "Chefs auto-buy missing ingredients up to this monthly budget. "
                "Set it to $0 for manual purchase requests."
            )
            new_budget = get_supply_budget(
                "Enter the monthly auto-supply budget: $"
            )
            if is_exit_response(new_budget):
                print("Cancelled budget change.")
            else:
                staff_supply_budget = new_budget # type: ignore
                print(
                    f"Auto-supply budget set to ${staff_supply_budget:.2f}. "
                    f"Spent so far this month: ${auto_supply_spent:.2f}."
                )
            press_enter()
            continue

        if selection == "1":
            print("Available Staff Roles:")
            role_names = list(staff_roles)
            for role_index, role_name in enumerate(role_names, start=1):
                role_details = staff_roles[role_name]
                print(
                    f"{role_index}. {role_name} - "
                    f"Cost ${role_details['hourly_cost']:.2f}/h - "
                    f"Worth ${role_details['hourly_worth']:.2f}/h - "
                    f"Initial Cost ${role_details['initial_cost']:.2f}"
                )

            role_choice = prompt("Choose a staff role: ").strip()
            if not role_choice.isdigit() or int(role_choice) not in range(1, len(role_names) + 1):
                print("Invalid staff role.")
                press_enter()
                continue

            role = role_names[int(role_choice) - 1]
            role_details = staff_roles[role]
            initial_cost = role_details["initial_cost"]

            if balance < initial_cost:
                print("Insufficient funds to hire this staff member.")
                press_enter()
                continue

            name = make_random_name()
            if name:
                if role == "Amateur Chef":
                    level = 1
                elif role in ("Intermediate Chef", "Cashier"):
                    level = 2
                else:
                    level = 3

                if role == "Cashier":
                    hired_staff = Cashier(name, level)
                    hired_staff.role = "Cashier"
                elif "Chef" in role:
                    hired_staff = Chef(name, level)
                else:
                    hired_staff = Staff(
                        name,
                        level,
                        role,
                        role_details["hourly_cost"],
                        role_details["hourly_worth"],
                        role_details["initial_cost"],
                    )
                hired_staff.log_activity(f"Hired as {role}.")
                staff_list.append(hired_staff)
                balance -= initial_cost
                print(
                    f"Hired {name} as {role}. "
                    f"Initial cost: ${initial_cost:.2f}. "
                    f"Salary: ${calculate_staff_salary(role_details):.2f}/month. "
                    f"Balance: ${balance:.2f}"
                )
            else:
                print("Failed to hire staff member.")
            press_enter()

        elif selection in ("2", "3"):
            if not staff_list:
                print("No staff members hired yet.")
                press_enter()
                continue

            print_staff_roster()

            choice = prompt("Enter the staff number: ").strip()
            if not choice.isdigit() or int(choice) not in range(1, len(staff_list) + 1):
                print("Invalid staff member.")
                press_enter()
                continue

            staff_index = int(choice) - 1
            if selection == "2":
                staff = staff_list[staff_index]
                role_details = staff_roles.get(staff["role"], {})
                new_cost = get_staff_hourly_cost(
                    f"Enter {staff['name']}'s hourly cost: $",
                    float(role_details.get("hourly_cost", 0.0)),
                )
                if is_exit_response(new_cost):
                    print("Cancelled pay change.")
                    press_enter()
                    continue
                staff["hourly_cost"] = new_cost
                staff["salary"] = calculate_staff_salary(staff)
                staff.log_activity(
                    f"Hourly pay updated to ${new_cost:.2f}."
                )
                print(
                    f"Updated {staff['name']} to "
                    f"${staff['hourly_cost']:.2f}/h, "
                    f"${staff['salary']:.2f}/month."
                )
            else:
                fired = staff_list.pop(staff_index)
                print(f"Fired {fired['name']}.")
            press_enter()

        elif selection == "4":
            if not staff_list:
                print("No staff members hired yet.")
            else:
                print_staff_roster()
            press_enter()

        elif selection == "5":
            staff_status_tab()
        elif selection == "7":
            print("Returning to the main menu.")
            press_enter()
            break
        else:
            print("Invalid selection.")
            press_enter()


# Generate and display customers.
# Show customers generated automatically by the game.
def customer_tab():
    if block_if_game_finished():
        return
    print("You selected Customers.")
    while True:
        clear()
        print_status_bar()
        selection = prompt(
            "Select an option:\n"
            "1. View Customers and Orders\n"
            "2. Fill an Order\n"
            "3. Exit\n> "
        ).strip()

        if is_exit_response(selection):
            break

        if selection == "1":
            if not customer_list:
                print("No customers yet.")
            else:
                print("Customers:")
                for index, customer in enumerate(customer_list, start=1):
                    order = customer.order
                    max_price = get_customer_max_price(customer)
                    price_note = (
                        ""
                        if customer_accepts_price(customer)
                        else " - current price is too high"
                    )
                    print(
                        f"{index}. {customer.return_name()} - "
                        f"Satisfaction: {customer.satisfaction}% - "
                        f"Patience: {customer.patience} turns - "
                        f"Will pay up to ${max_price:.2f}{price_note} - "
                        f"Order: {order['quantity']} {order['juice'].title()}"
                    )
            press_enter()

        elif selection == "2":
            if not shop_open:
                print(
                    "The shop is closed. Open it in Settings before filling "
                    "orders."
                )
                press_enter()
                continue
            if not customer_list:
                print("No customers have orders to fill.")
                press_enter()
                continue

            print("Customer Orders:")
            for index, customer in enumerate(customer_list, start=1):
                order = customer.order
                price_note = (
                    ""
                    if customer_accepts_price(customer)
                    else f" - will pay up to ${get_customer_max_price(customer):.2f}"
                )
                print(
                    f"{index}. {customer.return_name()} - "
                    f"{order['quantity']} {order['juice'].title()}{price_note}"
                )

            choice = prompt("Choose a customer order: ").strip()
            if not choice.isdigit() or int(choice) not in range(1, len(customer_list) + 1):
                print("Invalid customer.")
                press_enter()
                continue

            customer_index = int(choice) - 1
            customer = customer_list[customer_index]
            order = customer.order
            if not customer_accepts_price(customer):
                print(
                    f"{customer.return_name()} will pay up to "
                    f"${get_customer_max_price(customer):.2f} for "
                    f"{order['juice']}, but the current price is "
                    f"${juice_prices[order['juice']]:.2f}."
                )
            else:
                earnings = fill_customer_order(customer_index)
                if earnings is None:
                    print(
                        f"Not enough {order['juice'].title()} in stock. "
                        f"Need {order['quantity']}, "
                        f"have {made_juices.get(order['juice'], 0)}."
                    )
                else:
                    print(
                        f"Filled {customer.return_name()}'s order for "
                        f"{order['quantity']} {order['juice'].title()} "
                        f"and earned ${earnings:.2f}."
                    )
            press_enter()

        elif selection == "3":
            print("Returning to the main menu.")
            press_enter()
            break
        else:
            print("Invalid selection.")
            press_enter()


# Generate a customer automatically after a random number of menu actions.
def generate_customer_at_random_interval():
    global customer_arrival_in

    if not shop_open:
        return

    customer_arrival_in -= 1
    if customer_arrival_in > 0:
        return

    customer_arrival_in = random.randint(CUSTOMER_ARRIVAL_MIN, CUSTOMER_ARRIVAL_MAX)
    if len(customer_list) >= MAX_CUSTOMERS:
        return

    customer = generate_random_customer()

    if customer:
        order = customer.order
        print(
            f"A customer arrived: {customer.return_name()} - "
            f"Satisfaction: {customer.satisfaction}% - "
            f"Will pay up to ${get_customer_max_price(customer):.2f} - "
            f"Orders {order['quantity']} {order['juice'].title()}"
        )
        press_enter()


# Finish the month: charge wages, then tax on monthly profit only.
def advance_month():
    global balance, month, turns_left_in_month, tax_rate
    global staff_earnings_since_payroll, monthly_revenue, monthly_ingredient_spend
    global auto_supply_spent, game_over

    if game_over:
        print("The business is bankrupt. Start a new game from Settings.")
        press_enter()
        return
    if game_won:
        print("Goal already reached. Start a new game from Settings.")
        press_enter()
        return

    month += 1
    turns_left_in_month = TURNS_PER_MONTH

    staff_wages = sum(calculate_staff_salary(staff) for staff in staff_list)
    staff_earned = staff_earnings_since_payroll
    revenue = monthly_revenue
    ingredient_spend = monthly_ingredient_spend
    profit = revenue - ingredient_spend - staff_wages
    taxes = max(0.0, profit) * tax_rate
    total_expenses = staff_wages + taxes

    print(f"Advanced to Month {month}.")
    print(f"Revenue: ${revenue:.2f}")
    print(f"Ingredient costs: ${ingredient_spend:.2f}")
    print(f"Taxable profit: ${profit:.2f}")
    staff_net = staff_earned - staff_wages
    staff_net_sign = "-" if staff_net < 0 else "+"
    print(f"Staff earned: ${staff_earned:.2f}")
    print(f"Staff wages: ${staff_wages:.2f}")
    print(f"Staff net: {staff_net_sign}${abs(staff_net):.2f}")
    print(f"Taxes: ${taxes:.2f}")
    print(f"Total expenses: ${total_expenses:.2f}")
    print(f"Auto-supply spent: ${auto_supply_spent:.2f}")
    staff_earnings_since_payroll = 0.0
    monthly_revenue = 0.0
    monthly_ingredient_spend = 0.0
    auto_supply_spent = 0.0

    if total_expenses > balance:
        balance = 0.0
        staff_list.clear()
        customer_list.clear()
        inventory.clear()
        cart.clear()
        for juice_name in made_juices:
            made_juices[juice_name] = 0
        close_shop()
        tax_rate = INITIAL_TAX_RATE
        game_over = True
        print("You could not cover this month's expenses.")
        print("GAME OVER: the business is bankrupt.")
        print("Your staff quit, customers left, and stock was liquidated.")
        print("Start a new game from Settings.")
    else:
        balance -= total_expenses
        tax_rate = min(MAX_TAX_RATE, tax_rate * TAX_RATE_GROWTH)

    print(f"New tax rate: {tax_rate * 100:.2f}%")
    print(f"Balance: ${balance:.2f}")
    press_enter()


# Display current business and tax information.
def settings_tab():
    while True:
        clear()
        print_status_bar()
        print("Settings")
        print("-" * 30)
        print(
            f"Month: {month} | Turns left: "
            f"{turns_left_in_month}/{TURNS_PER_MONTH}"
        )
        print(f"Tax rate: {tax_rate * 100:.2f}% (max {MAX_TAX_RATE * 100:.2f}%)")
        print(
            f"Month so far: Revenue ${monthly_revenue:.2f} | "
            f"Ingredients ${monthly_ingredient_spend:.2f} | "
            f"Auto-supply ${auto_supply_spent:.2f}/${staff_supply_budget:.2f}"
        )
        print(f"Goal: reach ${WIN_TARGET_BALANCE:.2f} (balance ${balance:.2f})")
        print(f"Shop open: {'Yes' if shop_is_open() else 'No'}")
        if game_over:
            print("Status: BANKRUPT - start a new game.")
        if game_won:
            print("Status: GOAL REACHED - start a new game to play again.")
        selection = prompt(
            "Select an option:\n"
            "1. End Month Early\n"
            "2. Open Shop\n"
            "3. Close Shop\n"
            "4. Exit\n"
            "5. Start New Game\n> "
        ).strip()

        if is_exit_response(selection):
            print("Returning to the main menu.")
            press_enter()
            break

        if selection == "1":
            advance_month()
        elif selection == "2":
            if open_shop():
                print("The shop is now open.")
            elif game_won:
                print("Goal already reached. Start a new game instead.")
            else:
                print(
                    "The business is bankrupt. Start a new game instead."
                )
            press_enter()
        elif selection == "3":
            close_shop()
            print("The shop is now closed.")
            press_enter()
        elif selection == "4":
            print("Returning to the main menu.")
            press_enter()
            break
        elif selection == "5":
            confirm = prompt(
                "Start a new game? Current progress will be lost. (y/n): "
            ).strip().lower()
            if not is_exit_response(confirm) and confirm in ("yes", "y"):
                reset_game()
                print("Started a new game.")
            else:
                print("New game cancelled.")
            press_enter()
        else:
            print("Invalid selection.")
            press_enter()


# One-screen reference for prices, stock, costs, and staff wages.
def help_tab():
    clear()
    inventory_counts = Counter(inventory)
    cart_counts = Counter(cart)

    print("Help - Business Reference")
    print("=" * 64)
    print(
        f"Balance: ${balance:.2f} | Month {month} | "
        f"Turns left: {turns_left_in_month}/{TURNS_PER_MONTH} | "
        f"Shop: {'OPEN' if shop_is_open() else 'CLOSED'}"
    )
    print(f"Tax rate: {tax_rate * 100:.2f}% (max {MAX_TAX_RATE * 100:.2f}%)")
    print("Tax is charged on monthly profit (revenue - ingredients - wages).")
    print("Wholesale sells stock at 50% of retail while the shop is open.")
    print(
        f"Goal: reach ${WIN_TARGET_BALANCE:.2f} in balance "
        f"(currently ${balance:.2f})."
    )
    print(
        f"Unlocked customer juices: "
        f"{', '.join(juice.title() for juice in get_customer_order_juices())}"
    )
    print("Crafting a juice unlocks it for customer orders; earlier recipes stay")
    print("more common. Satisfaction raises patience and willingness to pay.")
    print(
        f"Auto-supply budget: ${auto_supply_spent:.2f}/"
        f"${staff_supply_budget:.2f} used this month ($0 = manual requests)."
    )

    print("\nFruit Market & Inventory")
    print("-" * 64)
    print(f"{'Fruit':<14}{'Unit Price':>12}{'In Stock':>10}{'In Cart':>10}")
    for ingredient, unit_price in shop_items.items():
        price_text = f"${unit_price:.2f}"
        print(
            f"{ingredient.capitalize():<14}"
            f"{price_text:>12}"
            f"{inventory_counts[ingredient]:>10}"
            f"{cart_counts[ingredient]:>10}"
        )

    print("\nJuice Prices, Costs, and Recipes")
    print("-" * 64)
    print(
        f"{'Juice':<17}{'Price':>9}{'Cost':>9}{'Profit':>9}{'Stock':>7}  Recipe"
    )
    for juice_name, recipe in juice_recipes.items():
        price_text = f"${juice_prices[juice_name]:.2f}"
        cost_text = f"${get_juice_unit_cost(juice_name):.2f}"
        profit_text = f"${get_juice_unit_profit(juice_name):.2f}"
        print(
            f"{juice_name.title():<17}"
            f"{price_text:>9}"
            f"{cost_text:>9}"
            f"{profit_text:>9}"
            f"{made_juices[juice_name]:>7}  {format_recipe(recipe)}"
        )

    print("\nStaff Costs")
    print("-" * 64)
    for role, details in staff_roles.items():
        salary = details["hourly_cost"] * STAFF_HOURS_PER_MONTH
        salary_text = f"${salary:.2f}"
        initial_text = f"${details['initial_cost']:.2f}"
        if role == "Expert Chef":
            note = f" ({EXPERT_CHEF_ORDERS_PER_TURN} orders/turn)"
        else:
            note = ""
        print(
            f"{role:<18} Salary {salary_text:>8}/month  "
            f"Initial {initial_text:>7}{note}"
        )
    pending_requests = sum(1 for staff in staff_list if staff.pending_request)
    print(f"Hired: {len(staff_list)} ({get_staff_summary()})")
    print(f"Pending staff purchase requests: {pending_requests}")
    print("Staff pay cannot be cut below the base salary shown above.")
    print(
        "Customers will not pay above their willingness; adjust prices or "
        "wait for higher-satisfaction customers."
    )

    print("\nQuick Guide")
    print("-" * 64)
    print("SuperCart buys fruit. Make Juice turns fruit into stock.")
    print("Sell sets prices or sells stock wholesale at 50% while open.")
    print("Staff automates chef/cashier work; pay must stay at or above base.")
    print(
        "Chefs auto-buy within the budget and skip blocked orders; set it to "
        "$0 to use Approve/Deny purchase requests."
    )
    print("Each action uses a turn; 30 turns make a month.")
    print("Settings ends the month early, opens/closes the shop, or restarts.")
    print(f"Goal: reach ${WIN_TARGET_BALANCE:.2f} in balance to win the run.")
    print(f"Customers waiting: {len(customer_list)}")
    press_enter()


# ======================================================================
# TerminalTanks-style Full-Screen UI
# ======================================================================
RGB = tuple[int, int, int]
MIN_TUI_COLS = 76
MIN_TUI_ROWS = 22


class Palette:
    BG = (5, 9, 15)
    PANEL = (9, 16, 26)
    PANEL_HI = (16, 38, 52)
    LINE = (38, 118, 128)
    PRIMARY = (96, 232, 212)
    PRIMARY_DIM = (44, 116, 112)
    AMBER = (255, 184, 64)
    TEXT = (208, 222, 232)
    MUTED = (104, 124, 140)
    DANGER = (255, 92, 92)
    OK = (124, 240, 152)
    WHITE = (255, 255, 255)
    INK = (8, 12, 18)

    @classmethod
    def apply(cls, colors):
        for name, _label in PALETTE_FIELDS:
            color = colors.get(name) if isinstance(colors, dict) else None
            if not is_rgb_tuple(color):
                color = DEFAULT_PALETTE[name]
            setattr(cls, name, tuple(color))

    @classmethod
    def reset(cls):
        cls.apply(DEFAULT_PALETTE)


PALETTE_FIELDS = (
    ("BG", "BACKGROUND"),
    ("PANEL", "PANEL"),
    ("PANEL_HI", "HIGHLIGHT"),
    ("LINE", "BORDERS"),
    ("PRIMARY", "PRIMARY"),
    ("PRIMARY_DIM", "PRIMARY DIM"),
    ("AMBER", "ACCENT"),
    ("TEXT", "TEXT"),
    ("MUTED", "MUTED"),
    ("OK", "SUCCESS"),
    ("DANGER", "DANGER"),
    ("WHITE", "WHITE"),
    ("INK", "INK"),
)
DEFAULT_PALETTE = {
    name: getattr(Palette, name) for name, _label in PALETTE_FIELDS
}


def _palette_with(**overrides):
    palette = dict(DEFAULT_PALETTE)
    palette.update(overrides)
    return palette


COLOR_PRESETS = {
    "DEFAULT": dict(DEFAULT_PALETTE),
    "OCEAN": _palette_with(
        BG=(3, 14, 28),
        PANEL=(7, 24, 44),
        PANEL_HI=(12, 42, 68),
        LINE=(34, 128, 176),
        PRIMARY=(104, 224, 255),
        PRIMARY_DIM=(44, 104, 138),
        AMBER=(255, 198, 92),
        TEXT=(206, 230, 244),
        MUTED=(96, 132, 156),
        DANGER=(255, 111, 124),
        OK=(112, 239, 184),
        WHITE=(246, 251, 255),
        INK=(4, 18, 34),
    ),
    "SUNSET": _palette_with(
        BG=(26, 12, 20),
        PANEL=(42, 20, 28),
        PANEL_HI=(72, 32, 38),
        LINE=(206, 112, 72),
        PRIMARY=(255, 154, 96),
        PRIMARY_DIM=(154, 80, 62),
        AMBER=(255, 206, 102),
        TEXT=(246, 228, 214),
        MUTED=(164, 122, 112),
        DANGER=(255, 94, 112),
        OK=(190, 238, 144),
        WHITE=(255, 250, 244),
        INK=(36, 12, 20),
    ),
    "MONO": _palette_with(
        BG=(2, 8, 4),
        PANEL=(6, 18, 10),
        PANEL_HI=(14, 40, 22),
        LINE=(64, 168, 96),
        PRIMARY=(146, 255, 166),
        PRIMARY_DIM=(68, 150, 88),
        AMBER=(198, 255, 176),
        TEXT=(192, 236, 198),
        MUTED=(92, 140, 102),
        DANGER=(230, 255, 216),
        OK=(146, 255, 166),
        WHITE=(236, 255, 238),
        INK=(2, 10, 5),
    ),
}
COLOR_PRESET_ORDER = tuple(COLOR_PRESETS)


def is_rgb_tuple(color) -> bool:
    if not isinstance(color, (tuple, list)) or len(color) != 3:
        return False
    try:
        values = [int(channel) for channel in color]
    except (TypeError, ValueError):
        return False
    return all(0 <= channel <= 255 for channel in values)


def rgb_to_hex(color) -> str:
    red, green, blue = (int(channel) for channel in color)
    return f"#{red:02X}{green:02X}{blue:02X}"


def parse_rgb(value, fallback=None):
    if isinstance(value, str):
        raw = value.strip().lstrip("#")
        if len(raw) == 3:
            raw = "".join(ch * 2 for ch in raw)
        if len(raw) != 6:
            return fallback
        try:
            red = int(raw[0:2], 16)
            green = int(raw[2:4], 16)
            blue = int(raw[4:6], 16)
        except ValueError:
            return fallback
        return (red, green, blue)
    if is_rgb_tuple(value):
        return tuple(int(channel) for channel in value)
    return fallback


def sanitize_palette(raw) -> dict[str, RGB]:
    palette = dict(DEFAULT_PALETTE)
    if isinstance(raw, dict):
        for name in DEFAULT_PALETTE:
            if name in raw:
                parsed = parse_rgb(raw.get(name))
                if parsed is not None:
                    palette[name] = parsed
    return palette


def rgb_to_hsv(color) -> tuple[float, float, float]:
    red, green, blue = (channel / 255 for channel in color)
    return colorsys.rgb_to_hsv(red, green, blue)


def hsv_to_rgb(hue: float, saturation: float, value: float) -> RGB:
    red, green, blue = colorsys.hsv_to_rgb(
        hue % 1.0,
        clamp(saturation, 0.0, 1.0),
        clamp(value, 0.0, 1.0),
    )
    return (
        int(round(red * 255)),
        int(round(green * 255)),
        int(round(blue * 255)),
    )


class ColorMode(Enum):
    AUTO = "AUTO"
    TRUE = "24-BIT"
    ANSI256 = "256"
    ANSI16 = "16"


COLOR_MODE_ORDER = (
    ColorMode.AUTO,
    ColorMode.TRUE,
    ColorMode.ANSI256,
    ColorMode.ANSI16,
)
COLOR_MODE_LABELS = {
    ColorMode.AUTO: "AUTO",
    ColorMode.TRUE: "24-BIT",
    ColorMode.ANSI256: "256 COLORS",
    ColorMode.ANSI16: "16 COLORS",
}


def clamp(value, low, high):
    return low if value < low else high if value > high else value


def mix(a: RGB, b: RGB, t: float) -> RGB:
    if t <= 0:
        return a
    if t >= 1:
        return b
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def shade(c: RGB, k: float) -> RGB:
    return (
        min(255, int(c[0] * k)),
        min(255, int(c[1] * k)),
        min(255, int(c[2] * k)),
    )


def resolve_color_mode(mode: ColorMode) -> ColorMode:
    if mode is not ColorMode.AUTO:
        return mode
    env = os.environ
    if env.get("COLORTERM", "").lower() in ("truecolor", "24bit") or env.get("WT_SESSION"):
        return ColorMode.TRUE
    if os.name == "nt":
        return ColorMode.TRUE
    term = env.get("TERM", "")
    if any(key in term for key in ("kitty", "alacritty", "direct")):
        return ColorMode.TRUE
    if "256" in term or env.get("TERM_PROGRAM") in ("Apple_Terminal", "iTerm.app"):
        return ColorMode.ANSI256
    if "color" in term or term in ("xterm", "linux"):
        return ColorMode.ANSI16
    return ColorMode.ANSI256


_ANSI16 = [
    (0, 0, 0), (205, 49, 49), (13, 188, 121), (229, 229, 16),
    (36, 114, 200), (188, 63, 188), (17, 168, 205), (229, 229, 229),
    (102, 102, 102), (241, 76, 76), (35, 209, 139), (245, 245, 67),
    (59, 142, 234), (214, 112, 214), (41, 184, 219), (255, 255, 255),
]


def nearest16(color: RGB) -> int:
    return min(
        range(16),
        key=lambda i: sum((color[k] - _ANSI16[i][k]) ** 2 for k in range(3)),
    )


def to_256(color: RGB) -> int:
    r, g, b = color
    if abs(r - g) < 10 and abs(g - b) < 10:
        avg = (r + g + b) // 3
        if avg < 8:
            return 16
        if avg > 248:
            return 231
        return 232 + round((avg - 8) / 247 * 23)
    return 16 + 36 * round(r / 255 * 5) + 6 * round(g / 255 * 5) + round(b / 255 * 5)


BOX_STYLES = {
    "double": "╔╗╚╝═║",
    "single": "┌┐└┘─│",
    "round": "╭╮╰╯─│",
    "heavy": "┏┓┗┛━┃",
}


class Screen:
    """Double-buffered cell grid flushed as minimal ANSI updates."""

    def __init__(self, term, mode: ColorMode = ColorMode.AUTO):
        self.term = term
        self.cols = 0
        self.rows = 0
        self.back = []
        self._front = None
        self._pairs = {}
        self.mode = ColorMode.TRUE
        self.set_mode(mode)

    def set_mode(self, mode: ColorMode):
        self.mode = resolve_color_mode(mode)
        self._pairs.clear()
        self._front = None

    def resize(self, cols: int, rows: int):
        self.cols = max(0, int(cols))
        self.rows = max(0, int(rows))
        self._front = None
        self.clear()

    def force_redraw(self):
        self._front = None

    def clear(self, color: RGB = Palette.BG):
        blank = (" ", color, color)
        self.back = [[blank] * self.cols for _ in range(self.rows)]

    def put(self, x: int, y: int, ch: str, fg: RGB, bg: RGB | None = None):
        if 0 <= x < self.cols and 0 <= y < self.rows:
            if bg is None:
                old = self.back[y][x]
                bg = old[2]
            self.back[y][x] = (ch or " ", fg, bg)

    def text(self, x: int, y: int, text: str, fg: RGB, bg: RGB | None = None):
        for i, ch in enumerate(str(text)):
            if ch == "\n":
                continue
            if ch != " " or bg is not None:
                self.put(x + i, y, ch, fg, bg)

    def center(
        self,
        y: int,
        text: str,
        fg: RGB,
        bg: RGB | None = None,
        x0: int = 0,
        width: int | None = None,
    ):
        width = self.cols if width is None else width
        self.text(x0 + (width - len(text)) // 2, y, text, fg, bg)

    def fill(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        bg: RGB,
        ch: str = " ",
        fg: RGB = Palette.TEXT,
    ):
        cell = (ch, fg, bg)
        for yy in range(max(0, y), min(self.rows, y + h)):
            x0, x1 = max(0, x), min(self.cols, x + w)
            if x1 > x0:
                self.back[yy][x0:x1] = [cell] * (x1 - x0)

    def box(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        style: str = "double",
        fg: RGB = Palette.LINE,
        bg: RGB = Palette.PANEL,
        title: str = "",
        title_fg: RGB = Palette.PRIMARY,
    ):
        if w < 2 or h < 2:
            return
        tl, tr, bl, br, hz, vt = BOX_STYLES[style]
        self.fill(x, y, w, h, bg)
        for i in range(1, w - 1):
            self.put(x + i, y, hz, fg, bg)
            self.put(x + i, y + h - 1, hz, fg, bg)
        for j in range(1, h - 1):
            self.put(x, y + j, vt, fg, bg)
            self.put(x + w - 1, y + j, vt, fg, bg)
        for cx, cy, ch in (
            (x, y, tl),
            (x + w - 1, y, tr),
            (x, y + h - 1, bl),
            (x + w - 1, y + h - 1, br),
        ):
            self.put(cx, cy, ch, fg, bg)
        if title:
            label = clip_text(f" {title} ", max(0, w - 4))
            self.text(x + (w - len(label)) // 2, y, label, title_fg, bg)

    def _encode(self, fg: RGB, bg: RGB) -> str:
        if self.mode is ColorMode.TRUE:
            return (
                f"\x1b[38;2;{fg[0]};{fg[1]};{fg[2]};"
                f"48;2;{bg[0]};{bg[1]};{bg[2]}m"
            )
        if self.mode is ColorMode.ANSI256:
            return f"\x1b[38;5;{to_256(fg)};48;5;{to_256(bg)}m"
        f, b = nearest16(fg), nearest16(bg)
        return f"\x1b[{30 + f if f < 8 else 82 + f};{40 + b if b < 8 else 92 + b}m"

    def flush(self):
        if self._front is None:
            self._front = [[None] * self.cols for _ in range(self.rows)]
        out = []
        last_pair = None
        cur_x = cur_y = -1
        for y in range(self.rows):
            brow, frow = self.back[y], self._front[y]
            if brow == frow:
                continue
            for x in range(self.cols):
                cell = brow[x]
                if cell == frow[x]:
                    continue
                if cur_y != y or cur_x != x:
                    out.append(f"\x1b[{y + 1};{x + 1}H")
                pair = (cell[1], cell[2])
                if pair != last_pair:
                    seq = self._pairs.get(pair)
                    if seq is None:
                        if len(self._pairs) >= 512:
                            self._pairs.clear()
                        seq = self._pairs[pair] = self._encode(*pair)
                    out.append(seq)
                    last_pair = pair
                out.append(cell[0])
                cur_x, cur_y = x + 1, y
            self._front[y] = brow[:]
        if out:
            self.term.write("".join(out))

    def to_text(self) -> str:
        return "\n".join("".join(cell[0] for cell in row) for row in self.back)


def clip_text(text: str, max_len: int) -> str:
    if max_len <= 0:
        return ""
    text = str(text)
    if len(text) <= max_len:
        return text
    if max_len == 1:
        return "…"
    return text[: max_len - 1] + "…"


_LOGO_GLYPHS = {
    "S": ["███████╗", "██╔════╝", "███████╗", "╚════██║", "███████║", "╚══════╝"],
    "U": ["██╗   ██╗", "██║   ██║", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "],
    "P": ["██████╗  ", "██╔══██╗ ", "██████╔╝ ", "██╔═══╝  ", "██║      ", "╚═╝      "],
    "E": ["███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "███████╗", "╚══════╝"],
    "R": ["██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██║  ██║", "╚═╝  ╚═╝"],
    "J": ["     ██╗", "     ██║", "     ██║", "     ██║", "██   ██║", "╚█████╔╝"],
    "I": ["██╗", "██║", "██║", "██║", "██║", "╚═╝"],
    "C": [" ██████╗", "██╔════╝", "██║     ", "██║     ", "╚██████╗", " ╚═════╝"],
    "N": ["███╗   ██╗", "████╗  ██║", "██╔██╗ ██║", "██║╚██╗██║", "██║ ╚████║", "╚═╝  ╚═══╝"],
    ".": ["   ", "   ", "   ", "   ", "██╗", "╚═╝"],
    " ": ["  ", "  ", "  ", "  ", "  ", "  "],
}


def big_word(word: str) -> list[str]:
    rows = [""] * 6
    for ch in word:
        glyph = _LOGO_GLYPHS[ch]
        width = max(len(line) for line in glyph)
        for i in range(6):
            rows[i] += glyph[i].ljust(width)
    return rows


def draw_juice_logo(screen: Screen, y: int, t: float, compact: bool = False) -> int:
    words = [big_word("SUPER")] if compact else [big_word("SUPER"), big_word("JUICE INC.")]
    shimmer = (t * 42) % 140 - 30
    for wi, rows in enumerate(words):
        width = len(rows[0])
        x0 = max(0, (screen.cols - width) // 2)
        for r, line in enumerate(rows):
            top = mix((150, 255, 235), (50, 150, 235), (r + wi * 6) / 11)
            for i, ch in enumerate(line):
                if ch == " ":
                    continue
                if ch == "█":
                    b = max(0.0, 1 - abs(i + r * 2 + wi * 14 - shimmer) / 9)
                    screen.put(
                        x0 + i,
                        y,
                        ch,
                        mix(top, (255, 255, 255), b * 0.75),
                        Palette.BG,
                    )
                else:
                    screen.put(x0 + i, y, ch, (30, 76, 100), Palette.BG)
            y += 1
        if wi < len(words) - 1:
            y += 1
    return y


def draw_keycaps(
    screen: Screen,
    x: int,
    y: int,
    pairs,
    bg: RGB | None = None,
):
    for key, desc in pairs:
        screen.text(x, y, key, Palette.AMBER, bg)
        x += len(key) + 1
        screen.text(x, y, desc, Palette.MUTED, bg)
        x += len(desc) + 3


def keycaps_width(pairs) -> int:
    return sum(len(key) + 1 + len(desc) + 3 for key, desc in pairs) - 3


def draw_keycaps_centered(
    screen: Screen,
    y: int,
    pairs,
    bg: RGB | None = None,
    x0: int = 0,
    width: int | None = None,
):
    width = screen.cols if width is None else width
    x = x0 + (width - keycaps_width(pairs)) // 2
    draw_keycaps(screen, max(x0, x), y, pairs, bg)


def draw_too_small(screen: Screen):
    screen.clear(Palette.BG)
    rows = screen.rows
    lines = (
        "SUPER JUICE INC. NEEDS A LARGER TERMINAL",
        f"Current: {screen.cols}x{screen.rows}",
        f"Minimum: {MIN_TUI_COLS}x{MIN_TUI_ROWS}  (recommended 96x28)",
        "Resize the window, or set SUPER_JUICE_CLASSIC=1 for text mode.",
    )
    y = max(0, rows // 2 - 2)
    for i, line in enumerate(lines):
        color = Palette.AMBER if i == 0 else Palette.TEXT if i == 2 else Palette.MUTED
        screen.center(y + i, clip_text(line, max(1, screen.cols - 2)), color)


class UISettings:
    def __init__(
        self,
        color_mode: ColorMode = ColorMode.AUTO,
        animations: bool = True,
        confirm_quit: bool = True,
        show_hints: bool = True,
        palette=None,
        seen_welcome: bool = True,
    ):
        self.color_mode = color_mode
        self.animations = animations
        self.confirm_quit = confirm_quit
        self.show_hints = show_hints
        self.palette = sanitize_palette(palette)
        self.seen_welcome = bool(seen_welcome)

    def to_dict(self):
        return {
            "version": 3,
            "color_mode": self.color_mode.value,
            "animations": bool(self.animations),
            "confirm_quit": bool(self.confirm_quit),
            "show_hints": bool(self.show_hints),
            "palette": {
                name: rgb_to_hex(color)
                for name, color in self.palette.items()
            },
            "seen_welcome": bool(self.seen_welcome),
        }

    @classmethod
    def from_dict(cls, data):
        settings = cls()
        if not isinstance(data, dict):
            return settings
        raw_mode = data.get("color_mode")
        for mode in COLOR_MODE_ORDER:
            if mode.value == raw_mode:
                settings.color_mode = mode
                break
        for field in ("animations", "confirm_quit", "show_hints"):
            value = data.get(field)
            if isinstance(value, bool):
                setattr(settings, field, value)
        settings.palette = sanitize_palette(data.get("palette"))
        seen_welcome = data.get("seen_welcome")
        if isinstance(seen_welcome, bool):
            settings.seen_welcome = seen_welcome
        return settings

    def apply_theme(self):
        Palette.apply(self.palette)


def load_ui_settings() -> UISettings:
    path = SAVE_DIRECTORY / "ui_settings.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return UISettings(seen_welcome=False)
    return UISettings.from_dict(raw)


def save_ui_settings(settings: UISettings) -> bool:
    path = SAVE_DIRECTORY / "ui_settings.json"
    try:
        SAVE_DIRECTORY.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
        temp_path.replace(path)
        return True
    except OSError:
        return False


def is_up_key(key: str) -> bool:
    return key in ("UP", "w", "W")


def is_down_key(key: str) -> bool:
    return key in ("DOWN", "s", "S")


def is_left_key(key: str) -> bool:
    return key in ("LEFT", "a", "A")


def is_right_key(key: str) -> bool:
    return key in ("RIGHT", "d", "D")


def is_confirm_key(key: str) -> bool:
    return key in ("ENTER", "SPACE")


def is_back_key(key: str) -> bool:
    return key == "ESC"


class KeyDecoder:
    CSI_KEYS = {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}

    def __init__(self):
        self.buffer = ""

    @staticmethod
    def map_char(ch: str):
        if ch in "\r\n":
            return "ENTER"
        if ch == " ":
            return "SPACE"
        if ch in "\x7f\x08":
            return "BACKSPACE"
        if ch == "\t":
            return "TAB"
        if ord(ch) < 32:
            return None
        return ch

    def feed(self, text: str):
        self.buffer += text
        return self.parse()

    def parse(self):
        keys = []
        s, i, n = self.buffer, 0, len(self.buffer)
        while i < n:
            ch = s[i]
            if ch == "\x1b":
                if i + 1 >= n:
                    keys.append("ESC")
                    i += 1
                    continue
                if s[i + 1] in "[O":
                    j = i + 2
                    while j < n and not ("@" <= s[j] <= "~"):
                        j += 1
                    if j >= n:
                        break
                    name = self.CSI_KEYS.get(s[j])
                    if name:
                        keys.append(name)
                    i = j + 1
                    continue
                keys.append("ESC")
                i += 1
                continue
            key = self.map_char(ch)
            if key:
                keys.append(key)
            i += 1
        self.buffer = s[i:]
        return keys


def parse_keys(text: str):
    return KeyDecoder().feed(text)


class MenuList:
    def __init__(self, items):
        self.items = list(items)
        self.index = 0

    def handle_key(self, key: str):
        if not self.items:
            return None
        if is_up_key(key):
            self.index = (self.index - 1) % len(self.items)
            return None
        if is_down_key(key):
            self.index = (self.index + 1) % len(self.items)
            return None
        if is_confirm_key(key):
            return self.index
        return None

    def draw(
        self,
        screen: Screen,
        cx: int,
        y: int,
        t: float,
        gap: int = 1,
        width: int = 30,
        bg: RGB | None = None,
    ):
        for i, label in enumerate(self.items):
            row = y + i * gap
            x0 = cx - width // 2
            if i == self.index:
                pulse = 0.5 + 0.5 * math.sin(t * 6)
                screen.fill(x0, row, width, 1, Palette.PANEL_HI)
                screen.center(row, label, Palette.WHITE, Palette.PANEL_HI, x0, width)
                arrow = mix(Palette.PRIMARY_DIM, Palette.PRIMARY, pulse)
                screen.put(x0 + 1, row, "▶", arrow, Palette.PANEL_HI)
                screen.put(x0 + width - 2, row, "◀", arrow, Palette.PANEL_HI)
            else:
                screen.center(row, label, Palette.MUTED, bg, x0, width)


class TerminalError(RuntimeError):
    pass


class TerminalIO:
    ENTER_SCREEN = "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J\x1b[H"
    LEAVE_SCREEN = "\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l"

    def __init__(self):
        self._active = False
        self._fd = -1
        self._saved = None
        self._out = getattr(sys.stdout, "buffer", None)
        self._decoder = KeyDecoder()
        self._signals_installed = False
        self.redraw_requested = False
        atexit.register(self.stop)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def start(self):
        if self._active:
            return
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise TerminalError(
                "Interactive UI needs a terminal. Set SUPER_JUICE_CLASSIC=1 for text mode."
            )
        if os.name == "nt":
            self._start_windows()
        else:
            self._start_posix()
        self._decoder.buffer = ""
        self._active = True
        self.write(self.ENTER_SCREEN)

    enter = start

    def _start_posix(self):
        self._fd = sys.stdin.fileno()
        self._saved = termios.tcgetattr(self._fd)
        tty.setcbreak(self._fd)
        self._install_signals()

    def _start_windows(self):
        try:
            import ctypes

            kernel = ctypes.windll.kernel32
            kernel.SetConsoleOutputCP(65001)
            kernel.SetConsoleCP(65001)
            handle = kernel.GetStdHandle(-11)
            mode = ctypes.c_ulong()
            if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass

    def _install_signals(self):
        if self._signals_installed or os.name == "nt":
            return
        self._signals_installed = True
        try:
            signal.signal(signal.SIGTERM, self._terminate)
            if hasattr(signal, "SIGHUP"):
                signal.signal(signal.SIGHUP, self._terminate)
            if hasattr(signal, "SIGTSTP"):
                signal.signal(signal.SIGTSTP, self._on_suspend)
            if hasattr(signal, "SIGCONT"):
                signal.signal(signal.SIGCONT, self._on_resume)
        except (ValueError, OSError):
            pass

    @staticmethod
    def _terminate(signum, frame):
        raise SystemExit(128 + signum)

    def _on_suspend(self, signum, frame):
        was_active = self._active
        if was_active:
            self.stop()
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)
        signal.signal(signal.SIGTSTP, self._on_suspend)
        if was_active and not self._active:
            self.start()
            self.redraw_requested = True

    def _on_resume(self, signum, frame):
        if self._active:
            self.write(self.ENTER_SCREEN)
            self.redraw_requested = True

    def stop(self):
        if not self._active:
            return
        self._active = False
        self.write(self.LEAVE_SCREEN)
        if os.name != "nt" and self._saved is not None and self._fd >= 0:
            try:
                termios.tcsetattr(self._fd, termios.TCSAFLUSH, self._saved)
            except Exception:
                pass
        self._saved = None
        self._decoder.buffer = ""

    leave = stop

    def write(self, text: str):
        try:
            sys.stdout.flush()
        except (AttributeError, OSError, ValueError):
            pass
        if self._out is not None:
            try:
                self._out.write(text.encode("utf-8", "replace"))
                self._out.flush()
            except (BrokenPipeError, OSError):
                pass
            return
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            pass

    def size(self):
        sz = shutil.get_terminal_size((80, 24))
        return sz.columns, sz.lines

    def read_keys(self, timeout: float = 0.0):
        if not self._active:
            return []
        if os.name == "nt":
            return self._read_windows(timeout)
        if self._decoder.buffer:
            keys = self._decoder.parse()
            if keys:
                return keys
        try:
            ready = select.select([self._fd], [], [], max(0.0, timeout))[0]
        except (OSError, ValueError):
            return []
        if not ready:
            return []
        try:
            data = os.read(self._fd, 4096)
        except OSError:
            return []
        if not data or b"\x04" in data:
            raise EOFError
        if b"\x03" in data:
            raise KeyboardInterrupt
        return self._decoder.feed(data.decode("utf-8", "ignore"))

    def _read_windows(self, timeout: float):
        keys = []
        table = {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            while msvcrt.kbhit():
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):
                    name = table.get(msvcrt.getwch())
                    if name:
                        keys.append(name)
                elif ch == "\x03":
                    raise KeyboardInterrupt
                elif ch == "\x04":
                    raise EOFError
                elif ch == "\x1b":
                    keys.append("ESC")
                else:
                    key = KeyDecoder.map_char(ch)
                    if key:
                        keys.append(key)
            if keys or time.monotonic() >= deadline:
                return keys
            time.sleep(0.008)


def draw_status_header(screen: Screen, title: str):
    cols = screen.cols
    screen.box(1, 0, cols - 2, 3, "double", Palette.LINE, Palette.PANEL, title)
    x = 3
    limit = cols - 3
    segments = (
        ("BALANCE ", f"${balance:.2f}", Palette.PRIMARY),
        ("MONTH ", f"{month} · TURNS {turns_left_in_month}/{TURNS_PER_MONTH}", Palette.TEXT),
        (
            "SHOP ",
            "OPEN" if shop_is_open() else "CLOSED",
            Palette.OK if shop_is_open() else Palette.AMBER,
        ),
        ("CUSTOMERS ", str(len(customer_list)), Palette.TEXT),
    )
    for label, value, color in segments:
        if x + len(label) + len(value) > limit:
            break
        screen.text(x, 1, label, Palette.MUTED, Palette.PANEL)
        x += len(label)
        screen.text(x, 1, value, color, Palette.PANEL)
        x += len(value) + 2
    if game_over and x + 8 <= limit:
        screen.text(x, 1, "BANKRUPT", Palette.DANGER, Palette.PANEL)
    elif game_won and x + 12 <= limit:
        screen.text(x, 1, "GOAL REACHED", Palette.OK, Palette.PANEL)


def draw_goal_bar(screen: Screen, x: int, y: int, width: int, fraction: float):
    fraction = clamp(fraction, 0.0, 1.0)
    full = fraction * width
    for i in range(width):
        if i + 1 <= full:
            color = mix(Palette.PRIMARY, Palette.OK, fraction)
            screen.put(x + i, y, "█", color, Palette.PANEL)
        elif i < full:
            screen.put(x + i, y, "▌", Palette.PRIMARY, Palette.PANEL)
        else:
            screen.put(x + i, y, "░", (36, 52, 62), Palette.PANEL)


def short_money(value: float) -> str:
    if abs(value - round(value)) < 0.005:
        return f"${value:,.0f}"
    return f"${value:,.2f}"


def stock_line(name: str, count: int, width: int) -> str:
    """Keep the count visible when a narrow column has to truncate a name."""
    suffix = f" x{count}"
    text = str(name)
    if len(text) + len(suffix) <= width:
        return text + suffix
    return clip_text(text, max(1, width - len(suffix))) + suffix


class ConfirmDialog:
    def __init__(
        self,
        message: str,
        confirm_label: str = "YES",
        cancel_label: str = "NO",
        selected: int = 1,
    ):
        self.message = message
        self.confirm_label = confirm_label
        self.cancel_label = cancel_label
        self.selected = selected

    def handle_key(self, key: str):
        if is_left_key(key):
            self.selected = 0
            return None
        if is_right_key(key):
            self.selected = 1
            return None
        if key in ("y", "Y"):
            return True
        if key in ("n", "N"):
            return False
        if is_confirm_key(key):
            return self.selected == 0
        if is_back_key(key):
            return False
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        w = min(64, max(30, screen.cols - 8))
        h = 9
        x = max(0, (screen.cols - w) // 2)
        y = max(0, (screen.rows - h) // 2)
        screen.box(x, y, w, h, "double", Palette.AMBER, Palette.PANEL, "CONFIRM")
        screen.center(y + 2, clip_text(self.message, w - 4), Palette.TEXT, Palette.PANEL, x, w)
        labels = (self.confirm_label, self.cancel_label)
        gap = 4
        total = len(labels[0]) + gap + len(labels[1]) + 4
        bx = x + (w - total) // 2
        by = y + 4
        for i, label in enumerate(labels):
            text = f" {label} "
            if i == self.selected:
                screen.fill(bx, by, len(text), 1, Palette.PRIMARY)
                screen.text(bx, by, text, Palette.INK, Palette.PRIMARY)
            else:
                screen.text(bx, by, text, Palette.MUTED, Palette.PANEL)
            bx += len(text) + gap
        draw_keycaps_centered(
            screen,
            y + 6,
            (("A/D", "CHOOSE"), ("ENTER", "CONFIRM"), ("ESC", "CANCEL")),
            Palette.PANEL,
            x,
            w,
        )


class InputDialog:
    """Single-line modal input with validation for the full-screen UI."""

    def __init__(self, title, prompt_text, validator, initial="", hint=""):
        self.title = title
        self.prompt = prompt_text
        self.validator = validator
        self.text = str(initial)
        self.hint = hint
        self.error = ""

    def handle_key(self, key: str):
        if key == "ESC":
            return ("cancel", None)
        if key == "ENTER":
            value, error = self.validator(self.text.strip())
            if error:
                self.error = error
                return None
            self.error = ""
            return ("submit", value)
        if key == "BACKSPACE":
            self.text = self.text[:-1]
            self.error = ""
            return None
        if key == "SPACE":
            char = " "
        elif len(key) == 1 and key.isprintable():
            char = key
        else:
            return None
        if len(self.text) < 16:
            self.text += char
            self.error = ""
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        w = min(60, max(42, screen.cols - 8))
        h = 9
        x = max(0, (screen.cols - w) // 2)
        y = max(0, (screen.rows - h) // 2)
        screen.box(x, y, w, h, "double", Palette.PRIMARY, Palette.PANEL, self.title)
        prompt = clip_text(self.prompt, w - 6)
        screen.text(x + 3, y + 2, prompt, Palette.TEXT, Palette.PANEL)
        field_w = w - 6
        screen.fill(x + 3, y + 4, field_w, 1, Palette.PANEL_HI)
        cursor = "▏" if int(t * 2) % 2 == 0 else " "
        shown = clip_text(self.text, field_w - 3)
        screen.text(x + 4, y + 4, shown + cursor, Palette.WHITE, Palette.PANEL_HI)
        message = self.error or self.hint
        color = Palette.DANGER if self.error else Palette.MUTED
        if message:
            screen.center(
                y + 6,
                clip_text(message, w - 4),
                color,
                Palette.PANEL,
                x,
                w,
            )
        draw_keycaps_centered(
            screen,
            y + 7,
            (("TYPE", "VALUE"), ("ENTER", "OK"), ("ESC", "CANCEL")),
            Palette.PANEL,
            x,
            w,
        )


class ReportDialog:
    """In-UI turn report so arrivals and month events never print to the shell."""

    def __init__(self, title: str, lines):
        self.title = title
        self.lines = [str(line) for line in lines if str(line).strip()]
        self.scroll = 0
        self.max_scroll = 0

    def handle_key(self, key: str):
        if key in ("ENTER", "ESC", "SPACE"):
            return "close"
        if is_up_key(key) or key == "BACKSPACE":
            self.scroll = max(0, self.scroll - 1)
        elif is_down_key(key):
            self.scroll = min(self.max_scroll, self.scroll + 1)
        return None

    @staticmethod
    def _color_for(line: str):
        upper = line.upper()
        if "GOAL REACHED" in upper:
            return Palette.OK
        if "GAME OVER" in upper or "BANKRUPT" in upper or "COULD NOT" in upper:
            return Palette.DANGER
        if "A CUSTOMER ARRIVED" in upper or "NEW CUSTOMER" in upper:
            return Palette.PRIMARY
        if "MONTH ENDED" in upper or "ADVANCED TO MONTH" in upper:
            return Palette.AMBER
        if upper.startswith("CHEF ") or upper.startswith("CASHIER "):
            return Palette.TEXT
        return Palette.TEXT

    def draw(self, screen: Screen, t: float = 0.0):
        w = min(74, max(52, screen.cols - 6))
        h = min(screen.rows - 4, max(11, min(screen.rows - 4, 20)))
        x = max(0, (screen.cols - w) // 2)
        y = max(0, (screen.rows - h) // 2)
        screen.box(x, y, w, h, "double", Palette.AMBER, Palette.PANEL, self.title)
        wrap_width = max(8, w - 6)
        wrapped = []
        for line in self.lines:
            parts = textwrap.wrap(
                line,
                width=wrap_width,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [""]
            for part in parts:
                wrapped.append((part, self._color_for(line)))
        visible = max(1, h - 4)
        self.max_scroll = max(0, len(wrapped) - visible)
        self.scroll = min(self.scroll, self.max_scroll)
        for i in range(visible):
            index = self.scroll + i
            if index >= len(wrapped):
                break
            line, color = wrapped[index]
            screen.text(x + 3, y + 2 + i, clip_text(line, wrap_width), color, Palette.PANEL)
        footer = y + h - 2
        if self.max_scroll > 0:
            indicator = f"{self.scroll + 1}-{min(len(wrapped), self.scroll + visible)}/{len(wrapped)}"
            screen.text(x + 3, footer, indicator, Palette.MUTED, Palette.PANEL)
        draw_keycaps_centered(
            screen,
            footer,
            (("W/S", "SCROLL"), ("ENTER", "CLOSE")),
            Palette.PANEL,
            x,
            w,
        )
        screen.center(
            y + h - 1,
            "",
            Palette.MUTED,
            Palette.PANEL,
            x,
            w,
        )


class TitleScreen:
    def __init__(self, settings: UISettings):
        self.settings = settings
        self.menu = MenuList(["PLAY", "SETTINGS", "QUIT"])

    def handle_key(self, key: str):
        choice = self.menu.handle_key(key)
        if choice == 0:
            return "play"
        if choice == 1:
            return "settings"
        if choice == 2:
            return "quit_request"
        if is_back_key(key):
            return "quit_request"
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        compact = screen.rows < 24
        y = 0 if compact else max(0, (screen.rows - 24) // 2)
        y = draw_juice_logo(screen, y, t, compact=compact)
        if compact:
            screen.center(y, "▀▄▀  J U I C E   I N C .  ▀▄▀", Palette.AMBER, Palette.BG)
        else:
            screen.center(
                y,
                "F R E S H   J U I C E   ·   S M A R T   B U S I N E S S",
                Palette.AMBER,
                Palette.BG,
            )
        y += 1
        menu_y = y + 1
        self.menu.draw(screen, screen.cols // 2, menu_y, t, gap=2, width=32)
        if self.settings.show_hints:
            draw_keycaps_centered(
                screen,
                screen.rows - 3,
                (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "QUIT")),
                Palette.BG,
            )
        screen.center(
            screen.rows - 2,
            f"v{GAME_VERSION}  ·  pure Python, zero dependencies",
            Palette.MUTED,
            Palette.BG,
        )
        screen.center(
            screen.rows - 1,
            "created by huangzh283  ·  github.com/huangzh283",
            Palette.PRIMARY_DIM,
            Palette.BG,
        )


class ColorSpectrumScreen:
    """Interactive hue/saturation/brightness chart for the theme palette."""

    COMPONENTS = ("HUE", "SATURATION", "BRIGHTNESS")

    def __init__(self, settings: UISettings):
        self.settings = settings
        self.field_index = 0
        self.component_index = 0
        self.list_offset = 0
        self.notice = ""

    def current_token(self) -> str:
        return PALETTE_FIELDS[self.field_index][0]

    def current_color(self) -> RGB:
        token = self.current_token()
        return tuple(
            self.settings.palette.get(token, DEFAULT_PALETTE[token])
        )

    def current_preset_name(self) -> str:
        for name in COLOR_PRESET_ORDER:
            if self.settings.palette == COLOR_PRESETS[name]:
                return name
        return "CUSTOM"

    def _ensure_visible(self, visible: int):
        if self.field_index < self.list_offset:
            self.list_offset = self.field_index
        elif self.field_index >= self.list_offset + visible:
            self.list_offset = self.field_index - visible + 1
        max_offset = max(0, len(PALETTE_FIELDS) - visible)
        self.list_offset = max(0, min(self.list_offset, max_offset))

    def _adjust(self, direction: int):
        token = self.current_token()
        hue, saturation, value = rgb_to_hsv(self.current_color())
        if self.component_index == 0:
            if saturation < 0.05:
                saturation = 0.80
            if value < 0.05:
                value = 0.85
            hue = (hue + direction * 12.0 / 360.0) % 1.0
        elif self.component_index == 1:
            saturation = clamp(saturation + direction * 0.05, 0.0, 1.0)
        else:
            value = clamp(value + direction * 0.05, 0.0, 1.0)
        self.settings.palette[token] = hsv_to_rgb(hue, saturation, value)
        Palette.apply(self.settings.palette)

    def _reset_current(self):
        token, label = PALETTE_FIELDS[self.field_index]
        self.settings.palette[token] = DEFAULT_PALETTE[token]
        Palette.apply(self.settings.palette)
        self.notice = f"Reset {label} to default."

    def _reset_all(self):
        self.settings.palette.clear()
        self.settings.palette.update(DEFAULT_PALETTE)
        Palette.apply(self.settings.palette)
        self.notice = "Reset all colors to default."

    def _cycle_preset(self):
        current = self.current_preset_name()
        if current in COLOR_PRESET_ORDER:
            index = (COLOR_PRESET_ORDER.index(current) + 1) % len(COLOR_PRESET_ORDER)
        else:
            index = 0
        name = COLOR_PRESET_ORDER[index]
        self.settings.palette.clear()
        self.settings.palette.update(COLOR_PRESETS[name])
        Palette.apply(self.settings.palette)
        self.notice = f"Loaded preset: {name}."

    def handle_key(self, key: str):
        if is_back_key(key):
            return "back"
        if is_up_key(key):
            self.field_index = (self.field_index - 1) % len(PALETTE_FIELDS)
            return None
        if is_down_key(key):
            self.field_index = (self.field_index + 1) % len(PALETTE_FIELDS)
            return None
        if key in ("TAB", "ENTER", "SPACE"):
            self.component_index = (self.component_index + 1) % len(self.COMPONENTS)
            return None
        if key in ("1", "2", "3"):
            self.component_index = int(key) - 1
            return None
        if key in ("p", "P"):
            self._cycle_preset()
            return "changed"
        if key in ("x", "X"):
            self._reset_all()
            return "changed"
        if key in ("r", "R"):
            self._reset_current()
            return "changed"
        if is_left_key(key):
            self._adjust(-1)
            self.notice = ""
            return "changed"
        if is_right_key(key):
            self._adjust(1)
            self.notice = ""
            return "changed"
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        outer_x, outer_y = 1, 1
        outer_w, outer_h = screen.cols - 2, screen.rows - 2
        screen.box(
            outer_x,
            outer_y,
            outer_w,
            outer_h,
            "double",
            Palette.LINE,
            Palette.PANEL,
            "SETTINGS // COLOR SPECTRUM",
        )
        inner_y = 3
        inner_h = max(9, screen.rows - 7)
        left_x, left_w = 3, 25
        right_x = left_x + left_w + 2
        right_w = max(20, screen.cols - right_x - 3)

        screen.box(
            left_x,
            inner_y,
            left_w,
            inner_h,
            "double",
            Palette.LINE,
            Palette.PANEL,
            "PALETTE COLORS",
        )
        visible = max(1, inner_h - 2)
        self._ensure_visible(visible)
        for slot in range(visible):
            index = self.list_offset + slot
            if index >= len(PALETTE_FIELDS):
                break
            token, label = PALETTE_FIELDS[index]
            row = inner_y + 1 + slot
            selected = index == self.field_index
            bg = Palette.PANEL_HI if selected else Palette.PANEL
            screen.fill(left_x + 1, row, left_w - 2, 1, bg)
            color = self.settings.palette.get(token, DEFAULT_PALETTE[token])
            screen.text(left_x + 2, row, "██", color, bg)
            screen.text(
                left_x + 5,
                row,
                label,
                Palette.WHITE if selected else Palette.MUTED,
                bg,
            )

        screen.box(
            right_x,
            inner_y,
            right_w,
            inner_h,
            "double",
            Palette.LINE,
            Palette.PANEL,
            "SPECTRUM CHART",
        )
        rx = right_x + 2
        rw = right_w - 4
        row = inner_y + 2
        token, label = PALETTE_FIELDS[self.field_index]
        color = self.current_color()
        red, green, blue = color
        hue, saturation, value = rgb_to_hsv(color)
        screen.text(
            rx,
            row,
            clip_text(
                f"{label} · {rgb_to_hex(color)} · {self.current_preset_name()}",
                rw,
            ),
            Palette.PRIMARY,
            Palette.PANEL,
        )
        row += 1
        swatch_w = min(12, max(6, rw // 3))
        screen.fill(rx, row, swatch_w, 1, color)
        luminance = 0.299 * red + 0.587 * green + 0.114 * blue
        preview_fg = (8, 12, 18) if luminance > 140 else (255, 255, 255)
        screen.text(rx + 2, row, "PREVIEW", preview_fg, color)
        screen.text(
            rx + swatch_w + 2,
            row,
            clip_text(f"RGB {red:3d} {green:3d} {blue:3d}", rw - swatch_w - 2),
            Palette.TEXT,
            Palette.PANEL,
        )
        row += 2
        values = (
            ("HUE", f"{int(round(hue * 360)) % 360:3d} deg", hue),
            ("SATURATION", f"{int(round(saturation * 100)):3d}%", saturation),
            ("BRIGHTNESS", f"{int(round(value * 100)):3d}%", value),
        )
        bar_w = max(12, min(rw, 34))
        for index, (name, value_text, fraction) in enumerate(values):
            active = index == self.component_index
            screen.text(
                rx,
                row,
                f"{'▶ ' if active else '  '}{name}",
                Palette.AMBER if active else Palette.MUTED,
                Palette.PANEL,
            )
            screen.text(
                rx + rw - len(value_text),
                row,
                value_text,
                Palette.AMBER if active else Palette.TEXT,
                Palette.PANEL,
            )
            bar_row = row + 1
            cursor = int(round(fraction * (bar_w - 1)))
            for i in range(bar_w):
                t_value = i / (bar_w - 1) if bar_w > 1 else 0.0
                if index == 0:
                    bar_color = hsv_to_rgb(t_value, 1.0, 1.0)
                elif index == 1:
                    bar_color = hsv_to_rgb(hue, t_value, max(value, 0.55))
                else:
                    bar_color = hsv_to_rgb(hue, saturation, t_value)
                if active and i == cursor:
                    screen.put(rx + i, bar_row, "◆", Palette.WHITE, bar_color)
                else:
                    screen.put(rx + i, bar_row, "█", bar_color, Palette.PANEL)
            row += 2
        screen.text(
            rx,
            row,
            clip_text("TAB/1-3 channel · A/D adjust", rw),
            Palette.MUTED,
            Palette.PANEL,
        )
        if row + 1 < inner_y + inner_h - 1:
            screen.text(
                rx,
                row + 1,
                clip_text("R reset slot · X all · P preset", rw),
                Palette.MUTED,
                Palette.PANEL,
            )
        if row + 2 < inner_y + inner_h - 1 and self.notice:
            screen.text(
                rx,
                row + 2,
                clip_text(self.notice, rw),
                Palette.PRIMARY,
                Palette.PANEL,
            )
        if self.settings.show_hints:
            draw_keycaps_centered(
                screen,
                screen.rows - 3,
                (
                    ("W/S", "COLOR"),
                    ("TAB/1-3", "CHANNEL"),
                    ("A/D", "ADJUST"),
                    ("R", "RESET"),
                    ("ESC", "BACK"),
                ),
                Palette.PANEL,
            )


class SettingsScreen:
    ROWS = (
        ("COLOR MODE", "color_mode", "Choose how the interface emits terminal colors."),
        ("ANIMATIONS", "animations", "Logo shimmer and selection pulse."),
        ("CONFIRM QUIT", "confirm_quit", "Ask before closing the game."),
        ("SHOW KEY HINTS", "show_hints", "Show keyboard hints at the bottom of screens."),
        (
            "COLOR SPECTRUM",
            "spectrum",
            "Open the color spectrum to customize every theme color.",
        ),
    )

    def __init__(self, settings: UISettings):
        self.settings = settings
        self.index = 0
        self.mode = "main"
        self.spectrum = ColorSpectrumScreen(settings)

    def value_label(self, field: str) -> str:
        if field == "color_mode":
            return COLOR_MODE_LABELS[self.settings.color_mode]
        if field == "spectrum":
            return "CUSTOMIZE"
        return "ON" if getattr(self.settings, field) else "OFF"

    def _change(self, field: str, step: int):
        if field == "color_mode":
            idx = COLOR_MODE_ORDER.index(self.settings.color_mode)
            self.settings.color_mode = COLOR_MODE_ORDER[(idx + step) % len(COLOR_MODE_ORDER)]
        elif field == "spectrum":
            return
        else:
            setattr(self.settings, field, not getattr(self.settings, field))

    def handle_key(self, key: str):
        if self.mode == "spectrum":
            result = self.spectrum.handle_key(key)
            if result == "back":
                self.mode = "main"
                return None
            return result
        if is_back_key(key):
            return "back"
        if is_up_key(key):
            self.index = (self.index - 1) % len(self.ROWS)
            return None
        if is_down_key(key):
            self.index = (self.index + 1) % len(self.ROWS)
            return None
        field = self.ROWS[self.index][1]
        if field == "spectrum":
            if is_right_key(key) or is_confirm_key(key):
                self.mode = "spectrum"
            return None
        if is_left_key(key):
            self._change(field, -1)
            return "changed"
        if is_right_key(key) or is_confirm_key(key):
            self._change(field, 1)
            return "changed"
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        if self.mode == "spectrum":
            self.spectrum.draw(screen, t)
            return
        screen.clear(Palette.BG)
        w = min(68, max(40, screen.cols - 4))
        h = len(self.ROWS) * 2 + 8
        x = max(0, (screen.cols - w) // 2)
        y = max(0, (screen.rows - h) // 2)
        screen.box(x, y, w, h, "double", Palette.LINE, Palette.PANEL, "SETTINGS")
        for i, (label, field, _desc) in enumerate(self.ROWS):
            row = y + 2 + i * 2
            selected = i == self.index
            bg = Palette.PANEL_HI if selected else Palette.PANEL
            screen.fill(x + 2, row, w - 4, 1, bg)
            screen.text(x + 4, row, label, Palette.WHITE if selected else Palette.MUTED, bg)
            value = self.value_label(field)
            text = f"◄ {value} ►" if selected else value
            screen.text(
                x + w - 3 - len(text),
                row,
                text,
                Palette.PRIMARY if selected else Palette.TEXT,
                bg,
            )
        spectrum_label = "SPECTRUM"
        spectrum_x = x + 4
        spectrum_y = y + len(self.ROWS) * 2 + 2
        screen.text(spectrum_x, spectrum_y, spectrum_label, Palette.MUTED, Palette.PANEL)
        bar_x = spectrum_x + len(spectrum_label) + 2
        bar_width = max(4, x + w - 4 - bar_x)
        for i in range(bar_width):
            fraction = i / (bar_width - 1) if bar_width > 1 else 0.0
            color = hsv_to_rgb(fraction, 0.85, 0.90)
            screen.put(bar_x + i, spectrum_y, "█", color, Palette.PANEL)
        desc = self.ROWS[self.index][2]
        screen.center(y + h - 4, clip_text(desc, w - 4), Palette.MUTED, Palette.PANEL, x, w)
        if self.settings.show_hints:
            draw_keycaps_centered(
                screen,
                y + h - 3,
                (("A/D", "CHANGE"), ("ENTER", "TOGGLE"), ("ESC", "BACK")),
                Palette.PANEL,
                x,
                w,
            )


class OverviewScreen:
    def __init__(self, settings: UISettings):
        self.settings = settings

    def handle_key(self, key: str):
        if is_back_key(key) or is_confirm_key(key):
            return "back"
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        cols = screen.cols
        draw_status_header(screen, "SUPER JUICE INC. // BUSINESS OVERVIEW")
        top_y = 3
        top_h = max(8, min(11, screen.rows - 13))
        right_w = clamp(cols - 35, 45, 58)
        left_w = cols - 3 - right_w
        right_x = 1 + left_w + 1
        screen.box(
            1, top_y, left_w, top_h, "double", Palette.LINE, Palette.PANEL,
            "STOCK & SUPPLIES",
        )
        screen.box(
            right_x, top_y, right_w, top_h, "double", Palette.LINE, Palette.PANEL,
            "JUICE PRICES",
        )
        inner_top = top_y + 1
        inner_lines = top_h - 2
        left_x = 3
        made_w = 14
        made_x = left_w - 1 - made_w
        fruit_w = max(1, made_x - left_x - 1)
        screen.text(left_x, inner_top, "FRUIT", Palette.AMBER, Palette.PANEL)
        screen.text(made_x, inner_top, "MADE JUICE", Palette.AMBER, Palette.PANEL)
        inventory_counts = Counter(inventory)
        fruit_lines = [
            stock_line(
                ingredient.capitalize(),
                inventory_counts[ingredient],
                fruit_w,
            )
            for ingredient in shop_items
            if inventory_counts[ingredient] > 0
        ]
        juice_lines = [
            stock_line(juice_name.title(), amount, made_w)
            for juice_name, amount in made_juices.items()
            if amount > 0
        ]
        for i in range(max(0, inner_lines - 1)):
            row = inner_top + 1 + i
            left_text = fruit_lines[i] if i < len(fruit_lines) else ("None" if i == 0 else "")
            right_text = juice_lines[i] if i < len(juice_lines) else ("None" if i == 0 else "")
            screen.text(
                left_x, row, clip_text(left_text, fruit_w),
                Palette.TEXT, Palette.PANEL,
            )
            screen.text(
                made_x,
                row,
                clip_text(right_text, made_w),
                Palette.TEXT, Palette.PANEL,
            )
        price_text_width = right_w - 4
        col = max(6, min(8, (price_text_width - 23) // 3))
        stock_col = 3
        header = (
            f"{'JUICE':<16} {'PRICE':>{col}} {'COST':>{col}} "
            f"{'PROFIT':>{col}} {'QTY':>{stock_col}}"
        )
        screen.text(
            right_x + 2, inner_top, clip_text(header, price_text_width),
            Palette.AMBER, Palette.PANEL,
        )
        for i, (juice_name, _recipe) in enumerate(juice_recipes.items()):
            row = inner_top + 1 + i
            if row >= top_y + top_h - 1:
                break
            line = (
                f"{juice_name.title():<16} "
                f"{'$' + format(juice_prices[juice_name], '.2f'):>{col}} "
                f"{'$' + format(get_juice_unit_cost(juice_name), '.2f'):>{col}} "
                f"{'$' + format(get_juice_unit_profit(juice_name), '.2f'):>{col}} "
                f"{made_juices[juice_name]:>{stock_col}}"
            )
            profit = get_juice_unit_profit(juice_name)
            screen.text(
                right_x + 2,
                row,
                clip_text(line, price_text_width),
                Palette.OK if profit >= 0 else Palette.DANGER,
                Palette.PANEL,
            )
        bottom_y = top_y + top_h
        bottom_h = max(6, screen.rows - 3 - bottom_y)
        screen.box(
            1, bottom_y, cols - 2, bottom_h, "double", Palette.LINE, Palette.PANEL,
            "STAFF & CUSTOMERS",
        )
        mid = 1 + (cols - 2) // 2
        inner_row = bottom_y + 1
        inner_bottom = bottom_y + bottom_h - 1
        for row in range(inner_row, inner_bottom):
            screen.put(mid, row, "│", Palette.PRIMARY_DIM, Palette.PANEL)
        left_x = 3
        right_start = mid + 2
        left_max = mid - left_x - 1
        right_max = cols - 2 - right_start
        screen.text(left_x, inner_row, f"STAFF ({len(staff_list)})", Palette.AMBER, Palette.PANEL)
        screen.text(
            left_x,
            inner_row + 1,
            clip_text(get_staff_summary(), left_max),
            Palette.TEXT,
            Palette.PANEL,
        )
        pending = sum(1 for member in staff_list if member.pending_request)
        line = inner_row + 2
        if pending:
            screen.text(
                left_x,
                line,
                f"Pending purchase requests: {pending}",
                Palette.AMBER,
                Palette.PANEL,
            )
            line += 1
        for member in staff_list[: max(0, inner_bottom - line)]:
            status = get_staff_status(member)
            text = f"{member.return_name()} · {member['role']} · {status}"
            screen.text(left_x, line, clip_text(text, left_max), Palette.TEXT, Palette.PANEL)
            line += 1
        if not staff_list and inner_bottom - inner_row > 2:
            screen.text(left_x, inner_row + 2, "No staff hired.", Palette.MUTED, Palette.PANEL)
        screen.text(
            right_start,
            inner_row,
            f"CUSTOMERS ({len(customer_list)})",
            Palette.AMBER,
            Palette.PANEL,
        )
        if not customer_list:
            screen.text(right_start, inner_row + 1, "None waiting.", Palette.MUTED, Palette.PANEL)
        else:
            limit = max(0, inner_bottom - inner_row - 1)
            for idx, customer in enumerate(customer_list[:limit], start=1):
                order = customer.order
                text = (
                    f"{idx}. {customer.return_name()} · "
                    f"{order['juice'].title()} x{order['quantity']} · "
                    f"wait {customer.patience}"
                )
                color = Palette.TEXT if customer_accepts_price(customer) else Palette.DANGER
                screen.text(
                    right_start,
                    inner_row + idx,
                    clip_text(text, right_max),
                    color,
                    Palette.PANEL,
                )
        if self.settings.show_hints:
            draw_keycaps_centered(
                screen,
                screen.rows - 3,
                (("ENTER", "BACK"), ("ESC", "BACK")),
                Palette.BG,
            )
        screen.center(
            screen.rows - 2,
            "Every action uses one turn · 30 turns make a month",
            Palette.MUTED,
            Palette.BG,
        )


class HubScreen:
    def __init__(self, settings: UISettings):
        self.settings = settings
        self.items = [entry[0] for entry in HUB_OPTIONS]
        self.menu = MenuList(self.items)

    def handle_key(self, key: str):
        choice = self.menu.handle_key(key)
        if choice is not None:
            return HUB_OPTIONS[choice][1]
        if is_back_key(key):
            return "title"
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        cols, rows = screen.cols, screen.rows
        draw_status_header(screen, "SUPER JUICE INC. // CONTROL ROOM")
        body_y = 3
        body_h = max(12, rows - 6)
        left_w = min(30, max(25, cols // 3))
        right_x = 1 + left_w + 1
        right_w = cols - right_x - 1
        screen.box(
            1, body_y, left_w, body_h, "double", Palette.LINE, Palette.PANEL,
            "OPERATIONS",
        )
        gap = 2 if len(self.items) * 2 + 6 <= body_h else 1
        menu_y = body_y + 2
        self.menu.draw(
            screen,
            1 + left_w // 2,
            menu_y,
            t,
            gap=gap,
            width=max(18, left_w - 4),
            bg=Palette.PANEL,
        )
        desc = HUB_OPTIONS[self.menu.index][2]
        desc_y = body_y + body_h - 3
        for i, line in enumerate(textwrap.wrap(desc, width=max(10, left_w - 4))[:2]):
            screen.center(
                desc_y + i,
                clip_text(line, left_w - 4),
                Palette.MUTED,
                Palette.PANEL,
                1,
                left_w,
            )
        top_h = 7
        screen.box(
            right_x, body_y, right_w, top_h, "double", Palette.LINE, Palette.PANEL,
            "DASHBOARD",
        )
        inner_x = right_x + 2
        inner_right = right_x + right_w - 3
        inner_w = right_x + right_w - 2 - inner_x
        balance_color = Palette.DANGER if game_over else Palette.PRIMARY
        row = body_y + 1
        screen.text(inner_x, row, "BALANCE", Palette.MUTED, Palette.PANEL)
        screen.text(inner_x + 8, row, f"${balance:.2f}", balance_color, Palette.PANEL)
        month_text = f"MONTH {month} · TURNS {turns_left_in_month}/{TURNS_PER_MONTH}"
        screen.text(
            inner_right - len(month_text) + 1, row, month_text,
            Palette.TEXT, Palette.PANEL,
        )
        row += 1
        fraction = balance / WIN_TARGET_BALANCE if WIN_TARGET_BALANCE > 0 else 0.0
        fraction_clamped = clamp(fraction, 0.0, 1.0)
        screen.text(inner_x, row, "GOAL", Palette.MUTED, Palette.PANEL)
        bar_x = inner_x + 5
        goal_text = (
            f"{short_money(balance)}/{short_money(WIN_TARGET_BALANCE)} "
            f"({round(fraction_clamped * 100)}%)"
        )
        bar_w = max(6, inner_w - 6 - len(goal_text) - 1)
        draw_goal_bar(screen, bar_x, row, bar_w, fraction_clamped)
        screen.text(bar_x + bar_w + 1, row, goal_text, Palette.TEXT, Palette.PANEL)
        row += 1
        shop_text = "OPEN" if shop_is_open() else "CLOSED"
        shop_color = Palette.OK if shop_is_open() else Palette.AMBER
        screen.text(inner_x, row, "SHOP", Palette.MUTED, Palette.PANEL)
        screen.text(inner_x + 6, row, shop_text, shop_color, Palette.PANEL)
        auto_text = f"AUTO ${auto_supply_spent:.2f}/${staff_supply_budget:.2f}"
        screen.text(
            inner_right - len(auto_text) + 1, row, auto_text,
            Palette.TEXT, Palette.PANEL,
        )
        row += 1
        finance_text = (
            f"Revenue ${monthly_revenue:.2f}  Ingredients "
            f"${monthly_ingredient_spend:.2f}  Tax {tax_rate * 100:.1f}%"
        )
        screen.text(
            inner_x, row, clip_text(finance_text, inner_w),
            Palette.TEXT, Palette.PANEL,
        )
        row += 1
        if game_over:
            staff_text = "BANKRUPT - start a new game from BUSINESS"
            staff_color = Palette.DANGER
        elif game_won:
            staff_text = "GOAL REACHED - start a new game from BUSINESS"
            staff_color = Palette.OK
        else:
            staff_text = f"Staff: {get_staff_summary()}"
            staff_color = Palette.TEXT
        screen.text(inner_x, row, clip_text(staff_text, inner_w), staff_color, Palette.PANEL)

        floor_y = body_y + top_h
        floor_h = body_h - top_h
        screen.box(
            right_x, floor_y, right_w, floor_h, "double", Palette.LINE, Palette.PANEL,
            "SHOP FLOOR",
        )
        floor_x = right_x + 2
        floor_w = right_w - 4
        row = floor_y + 2
        floor_end = floor_y + floor_h - 1
        pending = sum(1 for member in staff_list if member.pending_request)
        screen.text(
            floor_x,
            row,
            f"Customers: {len(customer_list)} waiting",
            Palette.PRIMARY,
            Palette.PANEL,
        )
        if pending:
            pend_text = f"Pending requests: {pending}"
            screen.text(
                floor_x + floor_w - len(pend_text),
                row,
                pend_text,
                Palette.AMBER,
                Palette.PANEL,
            )
        row += 1
        max_customers = max(1, floor_end - row - 4)
        if not customer_list:
            screen.text(floor_x, row, "None waiting.", Palette.MUTED, Palette.PANEL)
        else:
            for idx, customer in enumerate(customer_list[:max_customers], start=1):
                order = customer.order
                max_price = get_customer_max_price(customer)
                text = (
                    f"{idx}. {customer.return_name()} · {order['juice'].title()} "
                    f"x{order['quantity']} · wait {customer.patience} · "
                    f"pay≤${max_price:.2f}"
                )
                color = Palette.TEXT if customer_accepts_price(customer) else Palette.DANGER
                screen.text(floor_x, row, clip_text(text, floor_w), color, Palette.PANEL)
                row += 1
            if len(customer_list) > max_customers:
                screen.text(
                    floor_x,
                    row,
                    f"+{len(customer_list) - max_customers} more waiting",
                    Palette.MUTED,
                    Palette.PANEL,
                )
                row += 1
        stock_row = floor_end - 3
        counts = Counter(inventory)
        ingredient_text = ", ".join(
            f"{name.capitalize()} x{counts[name]}"
            for name in shop_items
            if counts[name] > 0
        ) or "none"
        made_text = ", ".join(
            f"{name.title()} x{amount}"
            for name, amount in made_juices.items()
            if amount > 0
        ) or "none"
        screen.text(
            floor_x,
            stock_row,
            clip_text(f"Fruit: {ingredient_text}", floor_w),
            Palette.TEXT,
            Palette.PANEL,
        )
        screen.text(
            floor_x,
            stock_row + 1,
            clip_text(f"Made juice: {made_text}", floor_w),
            Palette.TEXT,
            Palette.PANEL,
        )
        request_line = (
            f"Pending purchase requests: {pending}"
            if pending
            else "No pending purchase requests."
        )
        screen.text(
            floor_x,
            stock_row + 2,
            clip_text(request_line, floor_w),
            Palette.AMBER if pending else Palette.MUTED,
            Palette.PANEL,
        )
        if self.settings.show_hints:
            draw_keycaps_centered(
                screen,
                rows - 3,
                (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "TITLE")),
                Palette.BG,
            )
        screen.center(
            rows - 2,
            "Every action uses one turn · 30 turns make a month",
            Palette.MUTED,
            Palette.BG,
        )
        screen.center(
            rows - 1,
            f"v{GAME_VERSION}  ·  Super Juice INC.  ·  zero dependencies",
            Palette.PRIMARY_DIM,
            Palette.BG,
        )


class ActionScreen:
    title = "SUPER JUICE INC."

    def __init__(self, settings: UISettings):
        self.settings = settings
        self.notice = ""
        self.notice_color = Palette.TEXT

    def set_notice(self, message: str, color: RGB = Palette.TEXT):
        self.notice = str(message)
        self.notice_color = color

    def draw_footer(self, screen: Screen, hints):
        rows = screen.rows
        if self.notice:
            lines = textwrap.wrap(
                self.notice,
                width=max(12, screen.cols - 4),
                break_long_words=False,
                break_on_hyphens=False,
            )[:2]
            start = rows - 4 + (2 - len(lines))
            for i, line in enumerate(lines):
                screen.center(
                    start + i,
                    clip_text(line, max(12, screen.cols - 2)),
                    self.notice_color,
                    Palette.BG,
                )
        if self.settings.show_hints:
            draw_keycaps_centered(screen, rows - 2, hints, Palette.BG)
        screen.center(
            rows - 1,
            "Every action uses one turn · 30 turns make a month",
            Palette.MUTED,
            Palette.BG,
        )


def draw_split_panels(screen: Screen, left_title: str, right_title: str, left_w=None):
    body_y = 3
    body_h = max(8, screen.rows - 7)
    if left_w is None:
        left_w = clamp(screen.cols // 3 + 4, 28, 38)
    screen.box(1, body_y, left_w, body_h, "double", Palette.LINE, Palette.PANEL, left_title)
    right_x = left_w + 2
    right_w = max(10, screen.cols - right_x - 1)
    screen.box(
        right_x, body_y, right_w, body_h, "double", Palette.LINE,
        Palette.PANEL, right_title,
    )
    return body_y, body_h, left_w, right_x, right_w


def draw_menu_panel(screen: Screen, menu: MenuList, body_y: int, left_w: int, t: float):
    count = len(menu.items)
    gap = 2 if count <= 4 else 1
    width = max(14, left_w - 4)
    menu.draw(
        screen,
        1 + left_w // 2,
        body_y + 2,
        t,
        gap=gap,
        width=width,
        bg=Palette.PANEL,
    )


def draw_panel_lines(screen: Screen, x: int, y: int, width: int, max_lines: int, lines):
    for i, item in enumerate(lines[:max_lines]):
        if isinstance(item, tuple):
            text, color = item
        else:
            text, color = item, Palette.TEXT
        if text:
            screen.text(x, y + i, clip_text(str(text), width), color, Palette.PANEL)


def quantity_validator(maximum=None, extra_check=None):
    def validate(text):
        value = str(text).strip()
        if not value.isdigit():
            return None, "Please enter a whole number."
        quantity = int(value)
        if quantity < 1:
            return None, "Please enter at least 1."
        if maximum is not None and quantity > maximum:
            return None, f"Maximum is {maximum}."
        if extra_check is not None:
            error = extra_check(quantity)
            if error:
                return None, error
        return quantity, None

    return validate


def float_validator(minimum, maximum=None, label="value", non_negative=False):
    def validate(text):
        value = str(text).strip()
        try:
            number = float(value)
        except ValueError:
            return None, f"Please enter a valid {label}."
        if not math.isfinite(number):
            return None, f"Please enter a finite {label}."
        if non_negative and number < 0:
            return None, "Budget cannot be negative."
        if number < minimum:
            return None, f"Must be at least ${minimum:.2f}."
        if maximum is not None and number > maximum:
            return None, f"Cannot be more than ${maximum:.2f}."
        return round(number, 2), None

    return validate


class SuperCartScreen(ActionScreen):
    title = "SUPER JUICE INC. // SUPERCART"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.menu = MenuList(["BUY INGREDIENTS", "VIEW CART", "BACK"])
        self.item_names = list(shop_items)
        self.item_menu = MenuList(
            [f"{name.title()}  ${price:.2f}" for name, price in shop_items.items()]
        )
        self.mode = "menu"

    def _validate_quantity(self, item):
        def check(quantity):
            total = get_cart_total() + shop_items[item] * quantity
            if total > balance + 1e-9:
                return f"Insufficient funds. Your cart would cost ${total:.2f}."
            return None

        return quantity_validator(extra_check=check)

    def _add_item(self, item, quantity):
        if quantity is None:
            return None
        cost = shop_items[item] * quantity
        cart.extend([item] * quantity)
        self.set_notice(
            f"Added {quantity} {item}(s) to the cart for ${cost:.2f}. "
            f"Post-checkout balance: ${balance - get_cart_total():.2f}.",
            Palette.OK,
        )
        return None

    def _view_cart(self):
        if not cart:
            self.set_notice("Your cart is empty.", Palette.AMBER)
            return None
        total = get_cart_total()
        return (
            "confirm",
            {
                "message": f"Checkout {len(cart)} item(s) for ${total:.2f}?",
                "confirm_label": "CHECKOUT",
                "cancel_label": "CANCEL",
                "callback": self._checkout,
            },
        )

    def _checkout(self, decision):
        global balance, monthly_ingredient_spend

        if not decision:
            return None
        if not cart:
            self.set_notice("Your cart is empty.", Palette.AMBER)
            return None
        total = get_cart_total()
        if total > balance + 1e-9:
            self.set_notice("Insufficient funds for checkout.", Palette.DANGER)
            return None
        balance -= total
        monthly_ingredient_spend += total
        inventory.extend(cart)
        cart.clear()
        self.set_notice(
            f"Checkout complete! Your balance is now ${balance:.2f}.",
            Palette.OK,
        )
        self.mode = "menu"
        return None

    def handle_key(self, key: str):
        if key == "ESC":
            if self.mode == "menu":
                return ("close", None)
            self.mode = "menu"
            self.set_notice("")
            return None
        if self.mode == "menu":
            choice = self.menu.handle_key(key)
            if choice is None:
                return None
            if choice == 0:
                self.mode = "buy"
                self.set_notice("")
                return None
            if choice == 1:
                return self._view_cart()
            return ("close", None)

        choice = self.item_menu.handle_key(key)
        if choice is None:
            return None
        item = self.item_names[choice]
        return (
            "input",
            {
                "title": f"BUY {item.upper()}",
                "prompt": f"How many {item}s? (${shop_items[item]:.2f} each)",
                "validator": self._validate_quantity(item),
                "on_submit": lambda qty, item=item: self._add_item(item, qty),
            },
        )

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen,
            "SHOP" if self.mode == "buy" else "SUPERCART",
            "CART & BALANCE",
        )
        if self.mode == "buy":
            draw_menu_panel(screen, self.item_menu, body_y, left_w, t)
            hints = (("W/S", "NAVIGATE"), ("ENTER", "BUY"), ("ESC", "BACK"))
        else:
            draw_menu_panel(screen, self.menu, body_y, left_w, t)
            hints = (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK"))
        inner_x = right_x + 2
        inner_w = right_w - 4
        total = get_cart_total()
        lines = [
            (f"Balance: ${balance:.2f}", Palette.PRIMARY),
            (f"Cart total: ${total:.2f}", Palette.TEXT),
            (f"Post-checkout: ${balance - total:.2f}", Palette.TEXT),
            ("", Palette.TEXT),
            ("IN CART", Palette.AMBER),
        ]
        cart_counts = Counter(cart)
        if not cart_counts:
            lines.append(("Empty.", Palette.MUTED))
        for item in self.item_names:
            if cart_counts[item]:
                line_total = shop_items[item] * cart_counts[item]
                lines.append(
                    (f"{item.title()} x{cart_counts[item]}  ${line_total:.2f}", Palette.TEXT)
                )
        lines.append(("", Palette.TEXT))
        lines.append(("FRUIT ON HAND", Palette.AMBER))
        stock_counts = Counter(inventory)
        for item in self.item_names:
            lines.append(
                (f"{item.title()} x{stock_counts[item]}  ${shop_items[item]:.2f}", Palette.TEXT)
            )
        draw_panel_lines(screen, inner_x, body_y + 2, inner_w, body_h - 3, lines)
        self.draw_footer(screen, hints)


class MakeJuiceScreen(ActionScreen):
    title = "SUPER JUICE INC. // MAKE JUICE"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.juice_names = list(juice_recipes)
        self.menu = MenuList([name.title() for name in self.juice_names])

    def _craft(self, juice_name, quantity):
        if quantity is None:
            return None
        if not craft_juice(juice_name, quantity):
            self.set_notice(
                f"You do not have enough ingredients to make {juice_name}.",
                Palette.DANGER,
            )
            return None
        self.set_notice(f"Made {quantity} {juice_name}(s)!", Palette.OK)
        return None

    def handle_key(self, key: str):
        if key == "ESC":
            return ("close", None)
        choice = self.menu.handle_key(key)
        if choice is None:
            return None
        juice_name = self.juice_names[choice]
        if not inventory:
            self.set_notice(
                "Your ingredients are empty. Buy ingredients in SuperCart first.",
                Palette.AMBER,
            )
            return None
        counts = Counter(inventory)
        max_amount = get_max_juice_amount(juice_recipes[juice_name], counts)
        if max_amount <= 0:
            self.set_notice(
                f"You do not have enough ingredients to make {juice_name}.",
                Palette.AMBER,
            )
            return None
        return (
            "input",
            {
                "title": f"MAKE {juice_name.upper()}",
                "prompt": f"How many {juice_name}? (max {max_amount})",
                "validator": quantity_validator(maximum=max_amount),
                "on_submit": lambda qty, name=juice_name: self._craft(name, qty),
            },
        )

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen, "RECIPES", "JUICE DETAILS"
        )
        draw_menu_panel(screen, self.menu, body_y, left_w, t)
        juice_name = self.juice_names[self.menu.index]
        counts = Counter(inventory)
        max_amount = get_max_juice_amount(juice_recipes[juice_name], counts)
        unit_cost = get_juice_unit_cost(juice_name)
        unit_profit = get_juice_unit_profit(juice_name)
        lines = [
            (juice_name.title(), Palette.PRIMARY),
            (f"Recipe: {format_recipe(juice_recipes[juice_name])}", Palette.TEXT),
            (f"Cost: ${unit_cost:.2f}   Price: ${juice_prices[juice_name]:.2f}", Palette.TEXT),
            (
                f"Profit: ${unit_profit:.2f}/unit",
                Palette.OK if unit_profit >= 0 else Palette.DANGER,
            ),
            (f"Stock: {made_juices[juice_name]}   Can make: {max_amount}", Palette.TEXT),
            ("", Palette.TEXT),
            ("FRUIT ON HAND", Palette.AMBER),
        ]
        for ingredient in shop_items:
            if counts[ingredient]:
                lines.append((f"{ingredient.title()} x{counts[ingredient]}", Palette.TEXT))
        if not any(counts[ingredient] for ingredient in shop_items):
            lines.append(("No ingredients.", Palette.MUTED))
        lines.append(("", Palette.TEXT))
        lines.append(("Crafting unlocks it for customers.", Palette.MUTED))
        draw_panel_lines(
            screen, right_x + 2, body_y + 2, right_w - 4, body_h - 3, lines
        )
        self.draw_footer(
            screen,
            (("W/S", "NAVIGATE"), ("ENTER", "MAKE"), ("ESC", "BACK")),
        )


class SellScreen(ActionScreen):
    title = "SUPER JUICE INC. // SELL"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.menu = MenuList(["WHOLESALE JUICE", "SET JUICE PRICES", "BACK"])
        self.juice_names = list(juice_recipes)
        self.juice_menu = MenuList([name.title() for name in self.juice_names])
        self.mode = "menu"

    def _sell_wholesale(self, juice_name, quantity):
        global balance, monthly_revenue

        if quantity is None:
            return None
        if quantity > made_juices[juice_name]:
            self.set_notice(
                f"You only have {made_juices[juice_name]} {juice_name}(s) in stock.",
                Palette.DANGER,
            )
            return None
        unit_price = juice_prices[juice_name] * WHOLESALE_PRICE_RATE
        total = round(unit_price * quantity, 2)
        made_juices[juice_name] -= quantity
        balance += total
        monthly_revenue += total
        lines = [
            f"Sold {quantity} {juice_name}(s) wholesale for ${total:.2f} "
            f"(50% of retail; no cashier boost). New balance: ${balance:.2f}."
        ]
        with capture_game_output() as buffer:
            check_win_condition()
        lines.extend(captured_lines(buffer.getvalue()))
        return ("close", lines)

    def _set_price(self, juice_name, price):
        if price is None:
            return None
        juice_prices[juice_name] = price
        unit_profit = get_juice_unit_profit(juice_name)
        highest = round(
            DEFAULT_JUICE_PRICES[juice_name]
            * (1 + CUSTOMER_MAX_SATISFACTION / CUSTOMER_PRICE_WILLINGNESS_DIVISOR),
            2,
        )
        parts = [
            f"Set {juice_name} price to ${price:.2f}. "
            f"Profit is now ${unit_profit:.2f}/unit."
        ]
        color = Palette.OK
        if unit_profit <= 0:
            parts.append("Warning: does not cover ingredient costs.")
            color = Palette.AMBER
        if price > highest:
            parts.append(f"No customer will pay above ${highest:.2f}.")
            color = Palette.DANGER
        self.set_notice(" ".join(parts), color)
        return None

    def handle_key(self, key: str):
        if key == "ESC":
            if self.mode == "menu":
                return ("close", None)
            self.mode = "menu"
            self.set_notice("")
            return None
        if self.mode == "menu":
            choice = self.menu.handle_key(key)
            if choice is None:
                return None
            if choice == 0:
                if not shop_open:
                    self.set_notice(
                        "The shop is closed. Open it in Business before selling wholesale.",
                        Palette.DANGER,
                    )
                    return None
                if not any(made_juices.values()):
                    self.set_notice(
                        "You do not have any made juice to sell.",
                        Palette.AMBER,
                    )
                    return None
                self.mode = "wholesale"
                self.juice_menu.index = 0
                self.set_notice("")
                return None
            if choice == 1:
                self.mode = "price"
                self.juice_menu.index = 0
                self.set_notice("")
                return None
            return ("close", None)

        choice = self.juice_menu.handle_key(key)
        if choice is None:
            return None
        juice_name = self.juice_names[choice]
        if self.mode == "wholesale":
            available = made_juices[juice_name]
            if available <= 0:
                self.set_notice(f"You have no {juice_name} in stock.", Palette.AMBER)
                return None
            return (
                "input",
                {
                    "title": f"SELL {juice_name.upper()}",
                    "prompt": (
                        f"How many {juice_name}(s)? "
                        f"(stock {available}, wholesale "
                        f"${juice_prices[juice_name] * WHOLESALE_PRICE_RATE:.2f})"
                    ),
                    "validator": quantity_validator(maximum=available),
                    "on_submit": lambda qty, name=juice_name: self._sell_wholesale(name, qty),
                },
            )
        maximum = get_max_juice_price(juice_name)
        return (
            "input",
            {
                "title": f"SET {juice_name.upper()} PRICE",
                "prompt": f"Retail price (${MIN_JUICE_PRICE:.2f}-${maximum:.2f}): $",
                "validator": float_validator(MIN_JUICE_PRICE, maximum, "price"),
                "on_submit": lambda price, name=juice_name: self._set_price(name, price),
            },
        )

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        left_title = (
            "SELL MENU"
            if self.mode == "menu"
            else "WHOLESALE" if self.mode == "wholesale" else "SET PRICES"
        )
        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen, left_title, "MARKET"
        )
        if self.mode == "menu":
            draw_menu_panel(screen, self.menu, body_y, left_w, t)
            hints = (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK"))
        else:
            draw_menu_panel(screen, self.juice_menu, body_y, left_w, t)
            hints = (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK"))
        lines = [
            ("Wholesale sells at 50% of retail.", Palette.MUTED),
            ("The shop must be open.", Palette.MUTED),
            ("", Palette.TEXT),
            (
                f"{'JUICE':<15} {'PRICE':>6} {'COST':>6} {'PROFIT':>6} {'QTY':>3}",
                Palette.AMBER,
            ),
        ]
        for name in self.juice_names:
            profit = get_juice_unit_profit(name)
            lines.append(
                (
                    f"{name.title():<15} "
                    f"{'$' + format(juice_prices[name], '.2f'):>6} "
                    f"{'$' + format(get_juice_unit_cost(name), '.2f'):>6} "
                    f"{'$' + format(profit, '.2f'):>6} "
                    f"{made_juices[name]:>3}",
                    Palette.OK if profit >= 0 else Palette.DANGER,
                )
            )
        if self.mode != "menu":
            selected = self.juice_names[self.juice_menu.index]
            wholesale = juice_prices[selected] * WHOLESALE_PRICE_RATE
            lines.extend(
                [
                    ("", Palette.TEXT),
                    (f"SELECTED: {selected.title()}", Palette.PRIMARY),
                    (
                        f"Retail ${juice_prices[selected]:.2f} · "
                        f"Wholesale ${wholesale:.2f}",
                        Palette.TEXT,
                    ),
                    (f"Stock: {made_juices[selected]}", Palette.TEXT),
                ]
            )
        draw_panel_lines(
            screen, right_x + 2, body_y + 2, right_w - 4, body_h - 3, lines
        )
        self.draw_footer(screen, hints)


def draw_scroll_panel(screen: Screen, title: str, lines, scroll: int):
    body_y = 3
    body_h = max(8, screen.rows - 7)
    screen.box(
        1, body_y, screen.cols - 2, body_h, "double", Palette.LINE,
        Palette.PANEL, title,
    )
    visible = max(1, body_h - 3)
    max_scroll = max(0, len(lines) - visible)
    scroll = min(max(0, scroll), max_scroll)
    x = 3
    width = max(10, screen.cols - 8)
    draw_panel_lines(screen, x, body_y + 2, width, visible, lines[scroll:scroll + visible])
    return max_scroll, visible, scroll, len(lines)


class SavesScreen(ActionScreen):
    title = "SUPER JUICE INC. // SAVES"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.menu = MenuList(["SAVE GAME", "LOAD GAME", "DELETE SAVE", "BACK"])
        self.mode = "menu"
        self.slot_menu = MenuList([])
        self._refresh_slots()

    def _refresh_slots(self):
        if self.mode == "load":
            action = "LOAD"
        elif self.mode == "delete":
            action = "DELETE"
        else:
            action = "SAVE"
        labels = []
        for slot in range(1, 4):
            status = "SAVED" if get_save_path(slot).exists() else "EMPTY"
            labels.append(f"{action} SLOT {slot} · {status}")
        self.slot_menu = MenuList(labels)

    def _slot_summary(self, slot):
        path = get_save_path(slot)
        if not path.exists():
            return [("Status: EMPTY", Palette.MUTED)]
        try:
            modified = time.strftime(
                "%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime)
            )
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            return [
                ("Status: SAVED", Palette.OK),
                (f"Saved: {modified}", Palette.MUTED),
                (f"Balance: ${float(data.get('balance', 0.0)):.2f}", Palette.TEXT),
                (
                    f"Month {int(data.get('month', 1))} · "
                    f"Turns {int(data.get('turns_left_in_month', TURNS_PER_MONTH))}/{TURNS_PER_MONTH}",
                    Palette.TEXT,
                ),
                (
                    f"Staff: {len(data.get('staff_list', []))} · "
                    f"Customers: {len(data.get('customer_list', []))}",
                    Palette.TEXT,
                ),
            ]
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return [("Status: UNREADABLE SAVE", Palette.DANGER)]

    def _do_save(self, slot):
        with capture_game_output() as buffer:
            ok = save_game(slot)
        lines = captured_lines(buffer.getvalue())
        if ok:
            self.set_notice(f"Saved game to Save Slot {slot}.", Palette.OK)
        else:
            self.set_notice(
                lines[0] if lines else "Could not save game.", Palette.DANGER
            )
        self._refresh_slots()
        return None

    def _do_load(self, slot):
        with capture_game_output() as buffer:
            ok = load_game(slot)
        lines = captured_lines(buffer.getvalue())
        if ok:
            self.set_notice(
                f"Loaded Save Slot {slot}. Your balance is ${balance:.2f}.",
                Palette.OK,
            )
            self._refresh_slots()
            if lines:
                return ("report", ("LOAD REPORT", lines))
        else:
            self.set_notice(
                lines[0] if lines else "Could not load save.", Palette.DANGER
            )
        return None

    def _do_delete(self, slot):
        path = get_save_path(slot)
        if not path.exists():
            self.set_notice(f"Save Slot {slot} is already empty.", Palette.MUTED)
            self._refresh_slots()
            return None
        try:
            path.unlink()
            self.set_notice(f"Deleted Save Slot {slot}.", Palette.OK)
        except OSError as exc:
            self.set_notice(
                f"Could not delete Save Slot {slot}: {exc}.", Palette.DANGER
            )
        self._refresh_slots()
        return None

    def _cancel(self, message):
        self.set_notice(message, Palette.MUTED)
        return None

    def handle_key(self, key: str):
        if key == "ESC":
            if self.mode == "menu":
                return ("close", None)
            self.mode = "menu"
            self.set_notice("")
            return None
        if self.mode == "menu":
            choice = self.menu.handle_key(key)
            if choice is None:
                return None
            if choice == 0:
                self.mode = "save"
                self._refresh_slots()
                self.set_notice("")
                return None
            if choice == 1:
                self.mode = "load"
                self._refresh_slots()
                self.set_notice("")
                return None
            if choice == 2:
                self.mode = "delete"
                self._refresh_slots()
                self.set_notice("")
                return None
            return ("close", None)

        choice = self.slot_menu.handle_key(key)
        if choice is None:
            return None
        slot = choice + 1
        if self.mode == "save":
            if get_save_path(slot).exists():
                return (
                    "confirm",
                    {
                        "message": f"Overwrite Save Slot {slot} with current progress?",
                        "confirm_label": "OVERWRITE",
                        "cancel_label": "CANCEL",
                        "callback": lambda yes, slot=slot: (
                            self._do_save(slot)
                            if yes
                            else self._cancel("Save cancelled.")
                        ),
                    },
                )
            return self._do_save(slot)
        if self.mode == "delete":
            if not get_save_path(slot).exists():
                self.set_notice(
                    f"Save Slot {slot} is already empty.", Palette.MUTED
                )
                return None
            return (
                "confirm",
                {
                    "message": f"Delete Save Slot {slot}? This cannot be undone.",
                    "confirm_label": "DELETE",
                    "cancel_label": "CANCEL",
                    "callback": lambda yes, slot=slot: (
                        self._do_delete(slot)
                        if yes
                        else self._cancel("Delete cancelled.")
                    ),
                },
            )
        return (
            "confirm",
            {
                "message": f"Load Save Slot {slot}? Unsaved progress will be lost.",
                "confirm_label": "LOAD",
                "cancel_label": "CANCEL",
                "callback": lambda yes, slot=slot: (
                    self._do_load(slot)
                    if yes
                    else self._cancel("Load cancelled.")
                ),
            },
        )

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        left_title = {
            "menu": "SAVE & LOAD",
            "save": "SAVE GAME",
            "load": "LOAD GAME",
            "delete": "DELETE SAVE",
        }.get(self.mode, "SAVES")
        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen, left_title, "SLOT DETAILS"
        )
        if self.mode == "menu":
            draw_menu_panel(screen, self.menu, body_y, left_w, t)
            lines = [
                ("CURRENT GAME", Palette.AMBER),
                (f"Balance: ${balance:.2f}", Palette.PRIMARY),
                (f"Month {month} · Turns {turns_left_in_month}/{TURNS_PER_MONTH}", Palette.TEXT),
                (f"Shop: {'OPEN' if shop_open else 'CLOSED'}", Palette.TEXT),
                ("", Palette.TEXT),
                ("Saves are stored locally in saves/.", Palette.MUTED),
            ]
        else:
            draw_menu_panel(screen, self.slot_menu, body_y, left_w, t)
            lines = []
            if self.slot_menu.items:
                slot = self.slot_menu.index + 1
                lines.append((f"SAVE SLOT {slot}", Palette.AMBER))
                lines.extend(self._slot_summary(slot))
                lines.extend(
                    [
                        ("", Palette.TEXT),
                        ("CURRENT GAME", Palette.AMBER),
                        (f"Balance: ${balance:.2f}", Palette.PRIMARY),
                        (
                            f"Month {month} · Turns {turns_left_in_month}/{TURNS_PER_MONTH}",
                            Palette.TEXT,
                        ),
                    ]
                )
        draw_panel_lines(
            screen, right_x + 2, body_y + 2, right_w - 4, body_h - 3, lines
        )
        self.draw_footer(
            screen,
            (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK")),
        )


class StaffScreen(ActionScreen):
    title = "SUPER JUICE INC. // STAFF"
    MAIN_ITEMS = [
        "HIRE STAFF",
        "EDIT STAFF PAY",
        "FIRE STAFF",
        "VIEW STAFF",
        "STAFF STATUS",
        "AUTO-SUPPLY BUDGET",
        "BACK",
    ]
    STATUS_ITEMS = [
        "OVERALL STATUS",
        "EMPLOYEE DETAIL",
        "REVIEW PURCHASE REQUESTS",
        "BACK",
    ]

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.menu = MenuList(self.MAIN_ITEMS)
        self.role_names = list(staff_roles)
        self.role_menu = MenuList(self.role_names)
        self.status_menu = MenuList(self.STATUS_ITEMS)
        self.staff_select_menu = MenuList([])
        self.request_list_menu = MenuList([])
        self.request_action_menu = MenuList(["APPROVE", "DENY", "BACK"])
        self.mode = "menu"
        self.scroll = 0
        self.max_scroll = 0
        self.selected_staff_index = 0
        self.pending_staff = []

    def _make_staff_menu(self):
        labels = [
            clip_text(f"{member.return_name()} · {member['role']}", 24)
            for member in staff_list
        ]
        return MenuList(labels)

    def _open_staff_select(self, mode):
        if not staff_list:
            self.set_notice("No staff members hired yet.", Palette.AMBER)
            return None
        self.staff_select_menu = self._make_staff_menu()
        self.mode = mode
        self.set_notice("")
        return None

    def _hire(self, role):
        global balance

        details = staff_roles[role]
        initial_cost = details["initial_cost"]
        if balance < initial_cost:
            self.set_notice(
                "Insufficient funds to hire this staff member.", Palette.DANGER
            )
            return None
        with capture_game_output() as buffer:
            name = make_random_name()
        if not name:
            lines = captured_lines(buffer.getvalue())
            message = "Failed to hire staff member."
            if lines:
                message += f" {lines[0]}"
            self.set_notice(message, Palette.DANGER)
            return None
        if role == "Amateur Chef":
            level = 1
        elif role in ("Intermediate Chef", "Cashier"):
            level = 2
        else:
            level = 3
        if role == "Cashier":
            hired = Cashier(name, level)
            hired.role = "Cashier"
        elif "Chef" in role:
            hired = Chef(name, level)
        else:
            hired = Staff(
                name,
                level,
                role,
                details["hourly_cost"],
                details["hourly_worth"],
                details["initial_cost"],
            )
        hired.log_activity(f"Hired as {role}.")
        staff_list.append(hired)
        balance -= initial_cost
        self.mode = "menu"
        self.set_notice(
            f"Hired {name} as {role}. Cost ${initial_cost:.2f}. "
            f"Salary ${calculate_staff_salary(hired):.2f}/month. "
            f"Balance ${balance:.2f}.",
            Palette.OK,
        )
        return None

    def _pay_validator(self, minimum):
        def validate(text):
            value = str(text).strip()
            try:
                hourly = float(value)
            except ValueError:
                return None, "Please enter a valid hourly pay."
            if not math.isfinite(hourly):
                return None, "Please enter a finite hourly pay."
            if hourly < minimum:
                return (
                    None,
                    f"Minimum hourly pay for this role is ${minimum:.2f} "
                    f"(${minimum * STAFF_HOURS_PER_MONTH:.2f}/month).",
                )
            return round(hourly, 2), None

        return validate

    def _set_pay(self, index, value):
        if value is None:
            return None
        if not 0 <= index < len(staff_list):
            self.set_notice("That staff member is no longer available.", Palette.DANGER)
            return None
        member = staff_list[index]
        member["hourly_cost"] = value
        member["salary"] = calculate_staff_salary(member)
        member.log_activity(f"Hourly pay updated to ${value:.2f}.")
        self.mode = "menu"
        self.set_notice(
            f"Updated {member['name']} to ${member['hourly_cost']:.2f}/h, "
            f"${member['salary']:.2f}/month.",
            Palette.OK,
        )
        return None

    def _fire(self, index, decision):
        if not decision:
            self.set_notice("Fire cancelled.", Palette.MUTED)
            return None
        if 0 <= index < len(staff_list):
            fired = staff_list.pop(index)
            self.mode = "menu"
            self.set_notice(f"Fired {fired['name']}.", Palette.AMBER)
        return None

    def _budget_validator(self):
        def validate(text):
            value = str(text).strip()
            try:
                budget = float(value)
            except ValueError:
                return None, "Please enter a valid budget."
            if not math.isfinite(budget):
                return None, "Please enter a finite budget."
            if budget < 0:
                return None, "Budget cannot be negative."
            if budget > MAX_STAFF_SUPPLY_BUDGET:
                return (
                    None,
                    f"Budget cannot be more than ${MAX_STAFF_SUPPLY_BUDGET:.2f}.",
                )
            return round(budget, 2), None

        return validate

    def _set_budget(self, value):
        global staff_supply_budget

        if value is None:
            return None
        staff_supply_budget = value
        self.set_notice(
            f"Auto-supply budget set to ${staff_supply_budget:.2f}. "
            f"Spent so far this month: ${auto_supply_spent:.2f}.",
            Palette.OK,
        )
        return None

    def _request_budget_input(self):
        return (
            "input",
            {
                "title": "AUTO-SUPPLY BUDGET",
                "prompt": (
                    f"Monthly budget (spent ${auto_supply_spent:.2f} of "
                    f"${staff_supply_budget:.2f}): $"
                ),
                "hint": "Chefs auto-buy missing ingredients up to this budget. $0 = manual requests.",
                "validator": self._budget_validator(),
                "on_submit": self._set_budget,
            },
        )

    def _open_requests(self):
        self.pending_staff = [member for member in staff_list if member.pending_request]
        if not self.pending_staff:
            self.set_notice("No pending purchase requests.", Palette.MUTED)
            return None
        labels = []
        for member in self.pending_staff:
            request = member.pending_request
            labels.append(
                clip_text(
                    f"{member.return_name()} · ${float(request.get('cost', 0.0)):.2f}",
                    24,
                )
            )
        self.request_list_menu = MenuList(labels)
        self.mode = "requests"
        self.set_notice("")
        return None

    def _decide_request(self, decision):
        if decision == "APPROVE":
            with capture_game_output() as buffer:
                approve_staff_request(self._active_request_staff)
            lines = captured_lines(buffer.getvalue())
            self.set_notice(
                " ".join(lines) if lines else "Request approved.",
                Palette.OK if lines and lines[0].startswith("Approved") else Palette.DANGER,
            )
        elif decision == "DENY":
            with capture_game_output() as buffer:
                deny_staff_request(self._active_request_staff)
            lines = captured_lines(buffer.getvalue())
            self.set_notice(
                " ".join(lines) if lines else "Request denied.",
                Palette.AMBER,
            )
        self.mode = "status_menu"
        return None

    def handle_key(self, key: str):
        if self.mode == "menu":
            if key == "ESC":
                return ("close", None)
            choice = self.menu.handle_key(key)
            if choice is None:
                return None
            if choice == 0:
                self.mode = "hire_roles"
                self.set_notice("")
            elif choice in (1, 2):
                self._open_staff_select("edit_select" if choice == 1 else "fire_select")
            elif choice == 3:
                if not staff_list:
                    self.set_notice("No staff members hired yet.", Palette.AMBER)
                else:
                    self.mode = "view"
                    self.scroll = 0
                    self.set_notice("")
            elif choice == 4:
                self.mode = "status_menu"
                self.set_notice("")
            elif choice == 5:
                return self._request_budget_input()
            else:
                return ("close", None)
            return None

        if self.mode == "hire_roles":
            if key == "ESC":
                self.mode = "menu"
                self.set_notice("")
                return None
            choice = self.role_menu.handle_key(key)
            if choice is None:
                return None
            return self._hire(self.role_names[choice])

        if self.mode in ("edit_select", "fire_select"):
            if key == "ESC":
                self.mode = "menu"
                self.set_notice("")
                return None
            choice = self.staff_select_menu.handle_key(key)
            if choice is None:
                return None
            member = staff_list[choice]
            if self.mode == "edit_select":
                minimum = float(
                    staff_roles.get(member["role"], {}).get("hourly_cost", 0.0)
                )
                return (
                    "input",
                    {
                        "title": "EDIT STAFF PAY",
                        "prompt": f"{member['name']} hourly pay (min ${minimum:.2f}): $",
                        "validator": self._pay_validator(minimum),
                        "on_submit": lambda value, i=choice: self._set_pay(i, value),
                    },
                )
            return (
                "confirm",
                {
                    "message": f"Fire {member['name']}? This cannot be undone.",
                    "confirm_label": "FIRE",
                    "cancel_label": "CANCEL",
                    "callback": lambda yes, i=choice: self._fire(i, yes),
                },
            )

        if self.mode == "status_menu":
            if key == "ESC":
                self.mode = "menu"
                self.set_notice("")
                return None
            choice = self.status_menu.handle_key(key)
            if choice is None:
                return None
            if choice == 0:
                self.mode = "status_overall"
                self.scroll = 0
                self.set_notice("")
            elif choice == 1:
                self._open_staff_select("status_employee_select")
            elif choice == 2:
                self._open_requests()
            else:
                self.mode = "menu"
            return None

        if self.mode == "status_employee_select":
            if key == "ESC":
                self.mode = "status_menu"
                self.set_notice("")
                return None
            choice = self.staff_select_menu.handle_key(key)
            if choice is None:
                return None
            self.selected_staff_index = choice
            self.mode = "status_employee"
            self.scroll = 0
            return None

        if self.mode == "requests":
            if key == "ESC":
                self.mode = "status_menu"
                self.set_notice("")
                return None
            choice = self.request_list_menu.handle_key(key)
            if choice is None:
                return None
            self._active_request_staff = self.pending_staff[choice]
            self.mode = "request_action"
            self.request_action_menu.index = 0
            return None

        if self.mode == "request_action":
            if key == "ESC":
                self.mode = "requests"
                return None
            choice = self.request_action_menu.handle_key(key)
            if choice is None:
                return None
            if choice == 2:
                self.mode = "requests"
                return None
            return self._decide_request("APPROVE" if choice == 0 else "DENY")

        if self.mode in (
            "view",
            "status_overall",
            "status_employee",
        ):
            if key in ("ENTER", "ESC"):
                self.mode = "menu" if self.mode == "view" else "status_menu"
                self.set_notice("")
                return None
            if is_up_key(key):
                self.scroll = max(0, self.scroll - 1)
            elif is_down_key(key):
                self.scroll = min(self.max_scroll, self.scroll + 1)
            return None

        return None

    def _roster_lines(self):
        if not staff_list:
            return [("No staff members hired yet.", Palette.MUTED)]
        lines = []
        for index, member in enumerate(staff_list, start=1):
            lines.append(
                (
                    f"{index}. {member['name']} · {member['role']} · "
                    f"Level {member.return_level()}",
                    Palette.PRIMARY,
                )
            )
            lines.append((f"   Status: {get_staff_status(member)}", Palette.TEXT))
            lines.append(
                (
                    f"   ${member['hourly_cost']:.2f}/h · "
                    f"Worth ${member['hourly_worth']:.2f}/h · "
                    f"Salary ${member['salary']:.2f}/mo",
                    Palette.TEXT,
                )
            )
            lines.append(
                (
                    f"   Rest {get_staff_rest_time(member)} turns · "
                    f"Net worth ${calculate_staff_net_worth(member):.2f}/month",
                    Palette.MUTED,
                )
            )
        return lines

    def _overall_lines(self):
        lines = [
            (
                f"Auto-supply: ${auto_supply_spent:.2f}/"
                f"${staff_supply_budget:.2f} used",
                Palette.TEXT,
            ),
            ("", Palette.TEXT),
        ]
        if not staff_list:
            lines.append(("No staff hired.", Palette.MUTED))
            return lines
        pending = 0
        for index, member in enumerate(staff_list, start=1):
            lines.append(
                (
                    f"{index}. {member['name']} - {member['role']} - "
                    f"{get_staff_status(member)}",
                    Palette.TEXT,
                )
            )
            if member.pending_request:
                pending += 1
        lines.append(("", Palette.TEXT))
        lines.append((f"Summary: {get_staff_summary()}", Palette.PRIMARY))
        lines.append((f"Pending purchase requests: {pending}", Palette.AMBER if pending else Palette.MUTED))
        return lines

    def _employee_lines(self, member):
        lines = [
            (member["name"], Palette.PRIMARY),
            (f"Role: {member['role']}", Palette.TEXT),
            (f"Level: {member.return_level()}", Palette.TEXT),
            (f"Status: {get_staff_status(member)}", Palette.TEXT),
            (f"Rest time: {get_staff_rest_time(member)} turns", Palette.TEXT),
            (f"Salary: ${member['salary']:.2f}/month", Palette.TEXT),
            (f"Hourly cost: ${member['hourly_cost']:.2f}", Palette.TEXT),
            (f"Hourly worth: ${member['hourly_worth']:.2f}", Palette.TEXT),
            (f"Net worth: ${calculate_staff_net_worth(member):.2f}/month", Palette.TEXT),
        ]
        if isinstance(member, Chef):
            orders = EXPERT_CHEF_ORDERS_PER_TURN if member.level >= 3 else 1
            lines.append((f"Orders per turn: {orders}", Palette.TEXT))
            lines.append(
                (
                    f"Auto-supply budget: ${auto_supply_spent:.2f}/"
                    f"${staff_supply_budget:.2f} used this month",
                    Palette.TEXT,
                )
            )
        lines.append(("", Palette.TEXT))
        request = member.pending_request
        if request:
            lines.append(
                (
                    f"Pending request: {request.get('description', 'supplies')} "
                    f"for {request.get('customer_name', 'a customer')}'s "
                    f"{request.get('juice_quantity', 0)} {request.get('juice', 'juice')} "
                    f"- ${float(request.get('cost', 0.0)):.2f}",
                    Palette.AMBER,
                )
            )
            lines.append(("Review it under Staff Status > Purchase Requests.", Palette.MUTED))
        else:
            lines.append(("Pending request: none", Palette.MUTED))
        lines.append(("", Palette.TEXT))
        lines.append(("Recent activity:", Palette.AMBER))
        if not member.activity_log:
            lines.append(("  No recorded activity yet.", Palette.MUTED))
        else:
            for entry in member.activity_log:
                lines.append((f"  - {entry}", Palette.TEXT))
        return lines

    def _request_lines(self, member):
        request = member.pending_request
        if not request:
            return [("That request is no longer pending.", Palette.MUTED)]
        return [
            (f"{member['name']} ({member['role']})", Palette.PRIMARY),
            (f"Needs: {request.get('description', 'supplies')}", Palette.TEXT),
            (
                f"For {request.get('customer_name', 'a customer')}'s "
                f"{request.get('juice_quantity', 0)} {request.get('juice', 'juice')}",
                Palette.TEXT,
            ),
            (f"Cost: ${float(request.get('cost', 0.0)):.2f}", Palette.AMBER),
            (f"Balance: ${balance:.2f}", Palette.TEXT),
        ]

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        hints = (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK"))
        if self.mode in (
            "view",
            "status_overall",
            "status_employee",
        ):
            if self.mode == "view":
                title = "STAFF ROSTER"
                lines = self._roster_lines()
            elif self.mode == "status_overall":
                title = "STAFF OVERALL STATUS"
                lines = self._overall_lines()
            else:
                if not 0 <= self.selected_staff_index < len(staff_list):
                    self.selected_staff_index = 0
                if not staff_list:
                    lines = [("No staff members hired yet.", Palette.MUTED)]
                    title = "STAFF STATUS"
                else:
                    member = staff_list[self.selected_staff_index]
                    title = f"STAFF STATUS · {member['name'].upper()}"
                    lines = self._employee_lines(member)
            self.max_scroll, visible, scroll, total = draw_scroll_panel(
                screen, title, lines, self.scroll
            )
            self.scroll = scroll
            if total > visible:
                indicator = f"LINES {scroll + 1}-{min(total, scroll + visible)}/{total}"
                screen.fill(0, screen.rows - 1, screen.cols, 1, Palette.BG)
                screen.center(screen.rows - 1, indicator, Palette.MUTED, Palette.BG)
            self.draw_footer(
                screen,
                (("W/S", "SCROLL"), ("ENTER", "BACK"), ("ESC", "BACK")),
            )
            return

        if self.mode in ("menu", "hire_roles", "edit_select", "fire_select"):
            left_title = {
                "menu": "STAFF",
                "hire_roles": "HIRE STAFF",
                "edit_select": "EDIT PAY",
                "fire_select": "FIRE STAFF",
            }[self.mode]
            right_title = "STAFF SUMMARY"
        elif self.mode in ("status_menu", "status_employee_select"):
            left_title = (
                "STAFF STATUS"
                if self.mode == "status_menu"
                else "CHOOSE EMPLOYEE"
            )
            right_title = "AUTO-SUPPLY & TEAM"
        elif self.mode in ("requests", "request_action"):
            left_title = "PURCHASE REQUESTS" if self.mode == "requests" else "DECISION"
            right_title = "REQUEST DETAILS"
        else:
            left_title, right_title = "STAFF", "DETAILS"

        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen, left_title, right_title
        )
        inner_x = right_x + 2
        inner_w = right_w - 4
        card_lines = []
        if self.mode == "menu":
            draw_menu_panel(screen, self.menu, body_y, left_w, t)
            card_lines = self._overall_lines()
        elif self.mode == "hire_roles":
            draw_menu_panel(screen, self.role_menu, body_y, left_w, t)
            role = self.role_names[self.role_menu.index]
            details = staff_roles[role]
            salary = details["hourly_cost"] * STAFF_HOURS_PER_MONTH
            card_lines = [
                (role, Palette.PRIMARY),
                (f"Initial cost: ${details['initial_cost']:.2f}", Palette.TEXT),
                (f"Hourly cost: ${details['hourly_cost']:.2f}", Palette.TEXT),
                (f"Hourly worth: ${details['hourly_worth']:.2f}", Palette.TEXT),
                (f"Salary: ${salary:.2f}/month", Palette.TEXT),
                ("", Palette.TEXT),
                (f"Your balance: ${balance:.2f}", Palette.AMBER),
                ("Pay cannot be cut below the base salary.", Palette.MUTED),
                (
                    "Expert Chefs prepare 2 orders per turn."
                    if role == "Expert Chef"
                    else "Hiring adds this role to your team.",
                    Palette.MUTED,
                ),
            ]
        elif self.mode in ("edit_select", "fire_select"):
            draw_menu_panel(screen, self.staff_select_menu, body_y, left_w, t)
            if self.staff_select_menu.items and self.staff_select_menu.index < len(staff_list):
                member = staff_list[self.staff_select_menu.index]
                card_lines = [
                    (member["name"], Palette.PRIMARY),
                    (f"Role: {member['role']}", Palette.TEXT),
                    (f"Status: {get_staff_status(member)}", Palette.TEXT),
                    (f"Hourly cost: ${member['hourly_cost']:.2f}", Palette.TEXT),
                    (f"Salary: ${member['salary']:.2f}/month", Palette.TEXT),
                    (f"Minimum base: ${staff_roles.get(member['role'], {}).get('hourly_cost', 0.0):.2f}/h", Palette.MUTED),
                ]
        elif self.mode == "status_menu":
            draw_menu_panel(screen, self.status_menu, body_y, left_w, t)
            card_lines = self._overall_lines()
        elif self.mode == "status_employee_select":
            draw_menu_panel(screen, self.staff_select_menu, body_y, left_w, t)
            card_lines = self._overall_lines()
        elif self.mode == "requests":
            draw_menu_panel(screen, self.request_list_menu, body_y, left_w, t)
            if self.pending_staff and self.request_list_menu.index < len(self.pending_staff):
                card_lines = self._request_lines(
                    self.pending_staff[self.request_list_menu.index]
                )
        elif self.mode == "request_action":
            draw_menu_panel(screen, self.request_action_menu, body_y, left_w, t)
            card_lines = self._request_lines(self._active_request_staff)
        draw_panel_lines(
            screen, inner_x, body_y + 2, inner_w, body_h - 3, card_lines
        )
        self.draw_footer(screen, hints)


class CustomersScreen(ActionScreen):
    title = "SUPER JUICE INC. // CUSTOMERS"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.menu = MenuList(["VIEW CUSTOMERS", "FILL AN ORDER", "BACK"])
        self.customer_menu = MenuList([])
        self.mode = "menu"
        self.scroll = 0
        self.max_scroll = 0

    def _refresh_customer_menu(self):
        labels = []
        for customer in customer_list:
            order = customer.order
            labels.append(
                clip_text(
                    f"{customer.return_name()} · {order['juice'].title()} x{order['quantity']}",
                    24,
                )
            )
        self.customer_menu = MenuList(labels)

    def _view_lines(self):
        if not customer_list:
            return [("No customers yet.", Palette.MUTED)]
        lines = []
        for index, customer in enumerate(customer_list, start=1):
            order = customer.order
            max_price = get_customer_max_price(customer)
            current_price = juice_prices.get(order["juice"], 0.0)
            acceptable = customer_accepts_price(customer)
            lines.append(
                (
                    f"{index}. {customer.return_name()} · Satisfaction {customer.satisfaction}% · "
                    f"Patience {customer.patience} turns",
                    Palette.PRIMARY,
                )
            )
            status = "accepts current price" if acceptable else "current price is too high"
            color = Palette.TEXT if acceptable else Palette.DANGER
            lines.append(
                (
                    f"   Order: {order['quantity']} {order['juice'].title()} · "
                    f"Will pay up to ${max_price:.2f} · Now ${current_price:.2f} ({status})",
                    color,
                )
            )
        return lines

    def _fill_selected(self, customer_index):
        if not 0 <= customer_index < len(customer_list):
            self.set_notice("That customer is no longer waiting.", Palette.AMBER)
            return None
        customer = customer_list[customer_index]
        order = customer.order
        if not customer_accepts_price(customer):
            self.set_notice(
                f"{customer.return_name()} will pay up to "
                f"${get_customer_max_price(customer):.2f} for {order['juice']}, "
                f"but the current price is ${juice_prices[order['juice']]:.2f}.",
                Palette.DANGER,
            )
            return None
        have = made_juices.get(order["juice"], 0)
        if have < order["quantity"]:
            self.set_notice(
                f"Not enough {order['juice'].title()} in stock. "
                f"Need {order['quantity']}, have {have}.",
                Palette.AMBER,
            )
            return None
        with capture_game_output() as buffer:
            earnings = fill_customer_order(customer_index)
        lines = captured_lines(buffer.getvalue())
        if earnings is None:
            self.set_notice("Could not fill that order.", Palette.DANGER)
            return None
        sale_line = (
            f"Filled {customer.return_name()}'s order for {order['quantity']} "
            f"{order['juice'].title()} and earned ${earnings:.2f}."
        )
        return ("close", [sale_line] + lines)

    def handle_key(self, key: str):
        if self.mode == "menu":
            if key == "ESC":
                return ("close", None)
            choice = self.menu.handle_key(key)
            if choice is None:
                return None
            if choice == 0:
                self.mode = "view"
                self.scroll = 0
                self.set_notice("")
            elif choice == 1:
                if not shop_open:
                    self.set_notice(
                        "The shop is closed. Open it in Business before filling orders.",
                        Palette.DANGER,
                    )
                elif not customer_list:
                    self.set_notice(
                        "No customers have orders to fill.", Palette.AMBER
                    )
                else:
                    self._refresh_customer_menu()
                    self.mode = "fill"
                    self.set_notice("")
            else:
                return ("close", None)
            return None

        if key == "ESC":
            self.mode = "menu"
            self.set_notice("")
            return None
        if self.mode == "view":
            if key in ("ENTER",):
                self.mode = "menu"
                self.set_notice("")
                return None
            if is_up_key(key):
                self.scroll = max(0, self.scroll - 1)
            elif is_down_key(key):
                self.scroll = min(self.max_scroll, self.scroll + 1)
            return None

        choice = self.customer_menu.handle_key(key)
        if choice is None:
            return None
        return self._fill_selected(choice)

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        if self.mode == "view":
            lines = self._view_lines()
            self.max_scroll, visible, scroll, total = draw_scroll_panel(
                screen, "WAITING CUSTOMERS", lines, self.scroll
            )
            self.scroll = scroll
            if total > visible:
                indicator = f"LINES {scroll + 1}-{min(total, scroll + visible)}/{total}"
                screen.fill(0, screen.rows - 1, screen.cols, 1, Palette.BG)
                screen.center(screen.rows - 1, indicator, Palette.MUTED, Palette.BG)
            self.draw_footer(
                screen,
                (("W/S", "SCROLL"), ("ENTER", "BACK"), ("ESC", "BACK")),
            )
            return

        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen,
            "CUSTOMERS" if self.mode == "menu" else "FILL ORDER",
            "ORDER DETAILS",
        )
        inner_x = right_x + 2
        inner_w = right_w - 4
        lines = []
        if self.mode == "menu":
            draw_menu_panel(screen, self.menu, body_y, left_w, t)
            lines = [
                (f"Customers waiting: {len(customer_list)}", Palette.PRIMARY),
                (f"Shop: {'OPEN' if shop_open else 'CLOSED'}", Palette.TEXT),
                ("Satisfaction raises patience and pay.", Palette.MUTED),
                ("Staff serve acceptable orders.", Palette.MUTED),
            ]
        else:
            draw_menu_panel(screen, self.customer_menu, body_y, left_w, t)
            if customer_list and self.customer_menu.index < len(customer_list):
                customer = customer_list[self.customer_menu.index]
                order = customer.order
                max_price = get_customer_max_price(customer)
                current = juice_prices[order["juice"]]
                acceptable = customer_accepts_price(customer)
                lines = [
                    (customer.return_name(), Palette.PRIMARY),
                    (f"Satisfaction: {customer.satisfaction}%", Palette.TEXT),
                    (f"Patience: {customer.patience} turns", Palette.TEXT),
                    (
                        f"Order: {order['quantity']} {order['juice'].title()}",
                        Palette.TEXT,
                    ),
                    (
                        f"Will pay up to ${max_price:.2f} · Current ${current:.2f}",
                        Palette.TEXT if acceptable else Palette.DANGER,
                    ),
                    (
                        "Price is acceptable." if acceptable else "PRICE TOO HIGH",
                        Palette.OK if acceptable else Palette.DANGER,
                    ),
                    (
                        f"Stock: {made_juices.get(order['juice'], 0)}",
                        Palette.OK
                        if made_juices.get(order["juice"], 0) >= order["quantity"]
                        else Palette.AMBER,
                    ),
                ]
        draw_panel_lines(
            screen, inner_x, body_y + 2, inner_w, body_h - 3, lines
        )
        self.draw_footer(
            screen,
            (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK")),
        )


class BusinessScreen(ActionScreen):
    title = "SUPER JUICE INC. // BUSINESS"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.menu = MenuList(
            [
                "END MONTH EARLY",
                "OPEN SHOP",
                "CLOSE SHOP",
                "START NEW GAME",
                "BACK",
            ]
        )

    def _new_game(self, decision):
        if not decision:
            self.set_notice("New game cancelled.", Palette.MUTED)
            return None
        reset_game()
        self.set_notice("Started a new game.", Palette.OK)
        return None

    def handle_key(self, key: str):
        if key == "ESC":
            return ("close", None)
        choice = self.menu.handle_key(key)
        if choice is None:
            return None
        if choice == 0:
            if game_over:
                self.set_notice(
                    "The business is bankrupt. Start a new game.", Palette.DANGER
                )
                return None
            if game_won:
                self.set_notice(
                    "Goal already reached. Start a new game.", Palette.OK
                )
                return None
            with capture_game_output() as buffer:
                advance_month()
            lines = captured_lines(buffer.getvalue())
            if lines:
                return ("report", ("MONTH REPORT", lines))
            self.set_notice(f"Advanced to Month {month}.", Palette.PRIMARY)
            return None
        if choice == 1:
            if open_shop():
                self.set_notice("The shop is now open.", Palette.OK)
            elif game_won:
                self.set_notice(
                    "Goal already reached. Start a new game instead.", Palette.OK
                )
            else:
                self.set_notice(
                    "The business is bankrupt. Start a new game instead.",
                    Palette.DANGER,
                )
            return None
        if choice == 2:
            close_shop()
            self.set_notice("The shop is now closed.", Palette.AMBER)
            return None
        if choice == 3:
            return (
                "confirm",
                {
                    "message": "Start a new game? Current progress will be lost.",
                    "confirm_label": "START NEW",
                    "cancel_label": "CANCEL",
                    "callback": self._new_game,
                },
            )
        return ("close", None)

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        body_y, body_h, left_w, right_x, right_w = draw_split_panels(
            screen, "BUSINESS MENU", "BUSINESS STATUS"
        )
        draw_menu_panel(screen, self.menu, body_y, left_w, t)
        lines = [
            ("CURRENT MONTH", Palette.AMBER),
            (f"Month {month} · Turns left {turns_left_in_month}/{TURNS_PER_MONTH}", Palette.TEXT),
            (f"Tax rate: {tax_rate * 100:.2f}% (max {MAX_TAX_RATE * 100:.2f}%)", Palette.TEXT),
            (
                f"Revenue ${monthly_revenue:.2f} · Ingredients "
                f"${monthly_ingredient_spend:.2f}",
                Palette.TEXT,
            ),
            (
                f"Auto-supply ${auto_supply_spent:.2f}/${staff_supply_budget:.2f}",
                Palette.TEXT,
            ),
            (f"Goal: reach ${WIN_TARGET_BALANCE:.2f}", Palette.TEXT),
            (f"Balance: ${balance:.2f}", Palette.PRIMARY),
            (f"Shop open: {'Yes' if shop_is_open() else 'No'}", Palette.TEXT),
            ("", Palette.TEXT),
        ]
        if game_over:
            lines.append(("Status: BANKRUPT - start a new game.", Palette.DANGER))
        elif game_won:
            lines.append(("Status: GOAL REACHED - start a new game.", Palette.OK))
        else:
            lines.append(("Each turn is one action; 30 turns make a month.", Palette.MUTED))
        draw_panel_lines(
            screen, right_x + 2, body_y + 2, right_w - 4, body_h - 3, lines
        )
        self.draw_footer(
            screen,
            (("W/S", "NAVIGATE"), ("ENTER", "SELECT"), ("ESC", "BACK")),
        )


class HelpScreen(ActionScreen):
    title = "SUPER JUICE INC. // HELP"

    def __init__(self, settings: UISettings):
        super().__init__(settings)
        self.scroll = 0
        self.max_scroll = 0
        self.page_step = 10

    def _build_lines(self, width):
        width = max(20, width)
        lines = []

        def add(text="", color=Palette.TEXT):
            if not text:
                lines.append(("", color))
                return
            parts = textwrap.wrap(
                str(text), width=width, break_long_words=False, break_on_hyphens=False
            ) or [""]
            for part in parts:
                lines.append((part, color))

        def heading(text):
            if lines:
                lines.append(("", Palette.TEXT))
            lines.append((text, Palette.AMBER))

        add(
            f"Balance: ${balance:.2f} | Month {month} | "
            f"Turns left: {turns_left_in_month}/{TURNS_PER_MONTH} | "
            f"Shop: {'OPEN' if shop_is_open() else 'CLOSED'}"
        )
        add(f"Tax rate: {tax_rate * 100:.2f}% (max {MAX_TAX_RATE * 100:.2f}%)")
        add("Tax is charged on monthly profit (revenue - ingredients - wages).")
        add("Wholesale sells stock at 50% of retail while the shop is open.")
        add(
            f"Goal: reach ${WIN_TARGET_BALANCE:.2f} in balance "
            f"(currently ${balance:.2f})."
        )
        add(
            "Unlocked customer juices: "
            + ", ".join(juice.title() for juice in get_customer_order_juices())
        )
        add(
            "Crafting a juice unlocks it for customer orders; earlier recipes stay "
            "more common. Satisfaction raises patience and willingness to pay."
        )
        add(
            f"Auto-supply budget: ${auto_supply_spent:.2f}/"
            f"${staff_supply_budget:.2f} used this month ($0 = manual requests)."
        )

        heading("FRUIT MARKET & INVENTORY")
        counts = Counter(inventory)
        cart_counts = Counter(cart)
        add(f"{'Fruit':<14}{'Unit Price':>12}{'In Stock':>10}{'In Cart':>10}", Palette.MUTED)
        for ingredient, unit_price in shop_items.items():
            add(
                f"{ingredient.capitalize():<14}"
                f"{'$' + format(unit_price, '.2f'):>12}"
                f"{counts[ingredient]:>10}"
                f"{cart_counts[ingredient]:>10}"
            )

        heading("JUICE PRICES, COSTS, AND RECIPES")
        add(
            f"{'Juice':<17}{'Price':>8}{'Cost':>8}{'Profit':>8}{'Stock':>7}  Recipe",
            Palette.MUTED,
        )
        for juice_name, recipe in juice_recipes.items():
            row = (
                f"{juice_name.title():<17}"
                f"{'$' + format(juice_prices[juice_name], '.2f'):>8}"
                f"{'$' + format(get_juice_unit_cost(juice_name), '.2f'):>8}"
                f"{'$' + format(get_juice_unit_profit(juice_name), '.2f'):>8}"
                f"{made_juices[juice_name]:>7}"
            )
            add(row)
            add(f"    Recipe: {format_recipe(recipe)}", Palette.MUTED)

        heading("STAFF COSTS")
        for role, details in staff_roles.items():
            salary = details["hourly_cost"] * STAFF_HOURS_PER_MONTH
            note = (
                f" ({EXPERT_CHEF_ORDERS_PER_TURN} orders/turn)"
                if role == "Expert Chef"
                else ""
            )
            add(
                f"{role:<18} Salary ${salary:.2f}/month  "
                f"Initial ${details['initial_cost']:.2f}{note}"
            )
        pending = sum(1 for member in staff_list if member.pending_request)
        add(f"Hired: {len(staff_list)} ({get_staff_summary()})")
        add(f"Pending staff purchase requests: {pending}")
        add("Staff pay cannot be cut below the base salary shown above.")
        add(
            "Customers will not pay above their willingness; adjust prices or "
            "wait for higher-satisfaction customers."
        )

        heading("QUICK GUIDE")
        add("SuperCart buys fruit. Make Juice turns fruit into stock.")
        add("Sell sets prices or sells stock wholesale at 50% while open.")
        add("Staff automates chef/cashier work; pay must stay at or above base.")
        add(
            "Chefs auto-buy within the budget and skip blocked orders; set it to "
            "$0 to use Approve/Deny purchase requests."
        )
        add("Each action uses a turn; 30 turns make a month.")
        add(
            "Business ends the month early, opens/closes the shop, or restarts."
        )
        add(f"Customers waiting: {len(customer_list)}")
        return lines

    def handle_key(self, key: str):
        if key in ("ESC", "ENTER"):
            return ("close", None)
        if is_up_key(key):
            self.scroll = max(0, self.scroll - 1)
        elif is_down_key(key):
            self.scroll = min(self.max_scroll, self.scroll + 1)
        elif key == "SPACE":
            self.scroll = min(self.max_scroll, self.scroll + self.page_step)
        elif key == "BACKSPACE":
            self.scroll = max(0, self.scroll - self.page_step)
        return None

    def draw(self, screen: Screen, t: float = 0.0):
        screen.clear(Palette.BG)
        draw_status_header(screen, self.title)
        width = max(20, screen.cols - 8)
        lines = self._build_lines(width)
        self.max_scroll, visible, scroll, total = draw_scroll_panel(
            screen, "HELP · BUSINESS REFERENCE", lines, self.scroll
        )
        self.page_step = max(1, visible)
        self.scroll = scroll
        self.draw_footer(
            screen,
            (("W/S", "SCROLL"), ("SPACE", "PAGE"), ("ESC", "BACK")),
        )
        if total > visible:
            indicator = f"LINES {scroll + 1}-{min(total, scroll + visible)}/{total}"
            screen.fill(0, screen.rows - 1, screen.cols, 1, Palette.BG)
            screen.center(screen.rows - 1, indicator, Palette.MUTED, Palette.BG)


ACTION_SCREEN_CLASSES = {
    "supercart": SuperCartScreen,
    "make_juice": MakeJuiceScreen,
    "sell": SellScreen,
    "saves": SavesScreen,
    "staff": StaffScreen,
    "customers": CustomersScreen,
    "business": BusinessScreen,
    "help": HelpScreen,
}


HUB_OPTIONS = (
    ("OVERVIEW", "overview", "View stock, prices, staff, and customers."),
    ("SUPERCART", "supercart", "Buy fruit for the shop."),
    ("MAKE JUICE", "make_juice", "Turn fruit into finished juice stock."),
    ("SELL", "sell", "Set prices or sell stock wholesale."),
    ("SAVES", "saves", "Save or load a game slot."),
    ("STAFF", "staff", "Hire, pay, fire, and review purchase requests."),
    ("CUSTOMERS", "customers", "View waiting orders, patience, and prices."),
    ("BUSINESS", "business", "Month clock, shop state, tax, and new game."),
    ("HELP", "help", "Open the full business reference and guide."),
    ("TITLE SCREEN", "title", "Return to the title menu."),
    ("QUIT", "quit", "Close Super Juice INC."),
)

HUB_ACTION_FUNCTIONS = {
    "supercart": "supercart",
    "make_juice": "make_juice",
    "sell": "sell_juice",
    "saves": "save_tab",
    "staff": "staff_tab",
    "customers": "customer_tab",
    "business": "settings_tab",
    "help": "help_tab",
}


class InteractiveApp:
    def __init__(
        self,
        term,
        settings: UISettings | None = None,
        actions: dict | None = None,
        persist: bool = True,
    ):
        self.term = term
        self.settings = settings or UISettings()
        self.actions = dict(actions or {})
        self.persist = persist
        self.settings.apply_theme()
        self.title_screen = TitleScreen(self.settings)
        self.settings_screen = SettingsScreen(self.settings)
        self.hub_screen = HubScreen(self.settings)
        self.overview_screen = OverviewScreen(self.settings)
        self.current_action = None
        self.current_action_key = None
        self.confirm_dialog = None
        self.confirm_return = "title"
        self.confirm_callback = None
        self.input_dialog = None
        self.input_callback = None
        self.input_return = "action"
        self.report_dialog = None
        self.report_return = "hub"
        self.report_on_close = None
        self.mode = "title"
        self.running = True
        self.time = 0.0
        self.screen = None

    def _confirm(
        self,
        message: str,
        return_mode: str,
        confirm_label: str = "YES",
        cancel_label: str = "NO",
        callback=None,
        selected: int = 1,
    ):
        self.confirm_dialog = ConfirmDialog(
            message, confirm_label, cancel_label, selected
        )
        self.confirm_return = return_mode
        self.confirm_callback = callback
        self.mode = "confirm"

    def _open_confirm(self, spec):
        self._confirm(
            spec["message"],
            self.mode if self.mode == "action" else spec.get("return_mode", "title"),
            confirm_label=spec.get("confirm_label", "YES"),
            cancel_label=spec.get("cancel_label", "NO"),
            callback=spec.get("callback"),
            selected=spec.get("selected", 1),
        )

    def _open_input(self, spec):
        self.input_dialog = InputDialog(
            spec["title"],
            spec["prompt"],
            spec["validator"],
            initial=spec.get("initial", ""),
            hint=spec.get("hint", ""),
        )
        self.input_callback = spec.get("on_submit")
        self.input_return = self.mode if self.mode == "action" else "action"
        self.mode = "input"

    @staticmethod
    def report_title(lines, fallback: str = "SHOP REPORT"):
        text = "\n".join(str(line) for line in lines)
        upper = text.upper()
        if "GOAL REACHED" in upper:
            return "GOAL REACHED"
        if "GAME OVER" in upper or "BANKRUPT" in upper:
            return "GAME OVER"
        if "ADVANCED TO MONTH" in upper or "THE MONTH ENDED" in upper:
            return "MONTH REPORT"
        if "A CUSTOMER ARRIVED" in upper or "NEW CUSTOMER" in upper:
            return "CUSTOMER ARRIVED"
        return fallback

    def _show_report(self, title: str, lines, return_mode: str, on_close=None):
        cleaned = [str(line) for line in lines if str(line).strip()]
        if not cleaned:
            self.mode = return_mode
            if on_close is not None:
                on_close()
            return
        self.report_dialog = ReportDialog(title, cleaned)
        self.report_return = return_mode
        self.report_on_close = on_close
        self.mode = "report"

    def _show_welcome(self):
        self._show_report(
            "WELCOME TO SUPER JUICE INC.",
            [
                "Buy fruit in SUPERCART, then craft stock in MAKE JUICE.",
                "Set prices in SELL or fill orders in CUSTOMERS (shop must be open).",
                "Hire chefs and cashiers in STAFF; use BUSINESS to manage the shop and month.",
                "Each action uses one turn; 30 turns make a month.",
                "Goal: reach $2,000 in balance. Open HELP in the hub for the full guide.",
                "Press ENTER to open the control room.",
            ],
            "hub",
            on_close=self._mark_welcome_seen,
        )

    def _mark_welcome_seen(self):
        if not self.settings.seen_welcome:
            self.settings.seen_welcome = True
            if self.persist:
                save_ui_settings(self.settings)
        return None

    def _advance_turn_to_ui(self, prefix_lines=None):
        lines = []
        if prefix_lines:
            if isinstance(prefix_lines, str):
                lines.append(prefix_lines)
            else:
                lines.extend(str(line) for line in prefix_lines)
        if not is_game_finished():
            with capture_game_output() as buffer:
                advance_world()
            lines.extend(captured_lines(buffer.getvalue()))
        if lines:
            self._show_report(self.report_title(lines), lines, "hub")

    def _close_action(self, prefix_lines=None):
        self.current_action = None
        self.current_action_key = None
        self.mode = "hub"
        self._advance_turn_to_ui(prefix_lines)

    def _handle_action_event(self, event):
        if not event:
            return None
        kind, payload = event
        if kind == "close":
            self._close_action(payload)
        elif kind == "input":
            self._open_input(payload)
        elif kind == "confirm":
            self._open_confirm(payload)
        elif kind == "report":
            title, lines = payload
            self._show_report(title, lines, "action")
        return None

    def _resolve_action(self, key: str):
        if key in self.actions:
            return self.actions[key]
        function_name = HUB_ACTION_FUNCTIONS.get(key)
        if function_name is None:
            return None
        return globals().get(function_name)

    def _finish_turn_visible(self):
        if is_game_finished():
            return
        if turns_left_in_month == 1:
            advance_world()
            return
        output = io.StringIO()
        with redirect_stdout(output):
            advance_world()
        text = output.getvalue()
        if text.strip():
            print(text, end="")
            press_enter("Press Enter to return to the control room...")

    def execute_classic_action(self, key: str):
        """Run an injected legacy callback (kept for test hooks/overrides)."""
        func = self._resolve_action(key)
        if func is None:
            return
        self.term.leave()
        entered = False
        try:
            func()
            self._finish_turn_visible()
            entered = True
        finally:
            if entered:
                self.term.enter()
                if self.screen is not None:
                    self.screen.force_redraw()

    def execute_overview_turn(self):
        if is_game_finished():
            return
        with capture_game_output() as buffer:
            advance_world()
        lines = captured_lines(buffer.getvalue())
        if lines:
            self._show_report(self.report_title(lines), lines, "hub")

    def step_key(self, key: str):
        """Process one key. Returns None or (kind, payload) for the runner."""
        if self.mode == "confirm":
            decision = (
                self.confirm_dialog.handle_key(key)
                if self.confirm_dialog is not None
                else False
            )
            if decision is None:
                return None
            self.confirm_dialog = None
            return_mode = self.confirm_return
            callback = self.confirm_callback
            self.confirm_callback = None
            self.mode = return_mode
            if callback is not None:
                event = callback(decision)
                if event:
                    self._handle_action_event(event)
            elif decision:
                self.running = False
            return None

        if self.mode == "input":
            outcome = (
                self.input_dialog.handle_key(key)
                if self.input_dialog is not None
                else ("cancel", None)
            )
            if outcome is None:
                return None
            state, value = outcome
            self.input_dialog = None
            callback = self.input_callback
            self.input_callback = None
            self.mode = self.input_return
            if callback is not None:
                event = callback(value if state == "submit" else None)
                if event:
                    self._handle_action_event(event)
            return None

        if self.mode == "report":
            if (
                self.report_dialog is not None
                and self.report_dialog.handle_key(key) == "close"
            ):
                callback = self.report_on_close
                self.report_on_close = None
                self.report_dialog = None
                self.mode = self.report_return
                if callback is not None:
                    event = callback()
                    if event:
                        self._handle_action_event(event)
            return None

        if self.mode == "title":
            action = self.title_screen.handle_key(key)
            if action == "play":
                self.mode = "hub"
                if not self.settings.seen_welcome:
                    self._show_welcome()
            elif action == "settings":
                self.mode = "settings"
            elif action == "quit_request":
                if self.settings.confirm_quit:
                    self._confirm("Close Super Juice INC.?", "title")
                else:
                    self.running = False
            return None

        if self.mode == "settings":
            result = self.settings_screen.handle_key(key)
            if result == "back":
                self.mode = "title"
            elif result == "changed" and self.persist:
                save_ui_settings(self.settings)
            return None

        if self.mode == "hub":
            action = self.hub_screen.handle_key(key)
            if action == "overview":
                self.mode = "overview"
            elif action == "title":
                self.mode = "title"
            elif action == "quit":
                if self.settings.confirm_quit:
                    self._confirm("Close Super Juice INC.?", "hub")
                else:
                    self.running = False
            elif action:
                if action in self.actions:
                    return ("action", action)
                if is_game_finished() and action not in ("business", "help"):
                    message = "The game is over. Start a new game from Business."
                    title = "GAME OVER" if game_over else "GOAL REACHED"
                    self._show_report(title, [message], "hub")
                    return None
                screen_class = ACTION_SCREEN_CLASSES.get(action)
                if screen_class is not None:
                    self.current_action = screen_class(self.settings)
                    self.current_action_key = action
                    self.mode = "action"
                    return None
                return ("action", action)
            return None

        if self.mode == "action":
            if self.current_action is None:
                self.mode = "hub"
                return None
            event = self.current_action.handle_key(key)
            if event:
                self._handle_action_event(event)
            return None

        if self.mode == "overview":
            if self.overview_screen.handle_key(key) == "back":
                self.mode = "hub"
                return ("advance", None)
            return None

        return None

    def render(self, screen: Screen, t: float = 0.0):
        cols, rows = screen.cols, screen.rows
        if cols < MIN_TUI_COLS or rows < MIN_TUI_ROWS:
            draw_too_small(screen)
            return
        draw_t = t if self.settings.animations else 0.0
        mode = self.mode
        if mode == "confirm":
            screen.clear(Palette.BG)
            if self.confirm_dialog is not None:
                self.confirm_dialog.draw(screen, draw_t)
            return
        if mode == "report":
            screen.clear(Palette.BG)
            if self.report_dialog is not None:
                self.report_dialog.draw(screen, draw_t)
            return
        if mode == "input":
            if self.current_action is not None:
                self.current_action.draw(screen, draw_t)
            else:
                screen.clear(Palette.BG)
            if self.input_dialog is not None:
                self.input_dialog.draw(screen, draw_t)
            return
        if mode == "title":
            self.title_screen.draw(screen, draw_t)
        elif mode == "settings":
            self.settings_screen.draw(screen, draw_t)
        elif mode == "hub":
            self.hub_screen.draw(screen, draw_t)
        elif mode == "overview":
            self.overview_screen.draw(screen, draw_t)
        elif mode == "action" and self.current_action is not None:
            self.current_action.draw(screen, draw_t)

    def run(self):
        self.term.enter()
        screen = Screen(self.term, self.settings.color_mode)
        self.screen = screen
        last = time.monotonic()
        try:
            while self.running:
                now = time.monotonic()
                dt = min(max(now - last, 0.0), 0.1)
                last = now
                if self.settings.animations:
                    self.time += dt
                cols, rows = self.term.size()
                if (cols, rows) != (screen.cols, screen.rows):
                    screen.resize(cols, rows)
                resolved = resolve_color_mode(self.settings.color_mode)
                if resolved is not screen.mode:
                    screen.set_mode(resolved)
                if getattr(self.term, "redraw_requested", False):
                    screen.force_redraw()
                    self.term.redraw_requested = False
                screen.clear()
                self.render(screen, self.time)
                screen.flush()
                if screen.cols < MIN_TUI_COLS or screen.rows < MIN_TUI_ROWS:
                    keys = self.term.read_keys(0.1)
                    if any(key in ("q", "Q", "ESC") for key in keys):
                        self.running = False
                    continue
                timeout = 1 / 20 if self.settings.animations else 0.2
                keys = self.term.read_keys(timeout)
                for key in keys:
                    result = self.step_key(key)
                    if not self.running:
                        break
                    if result:
                        kind, payload = result
                        if kind == "action":
                            self.execute_classic_action(payload)
                        elif kind == "advance":
                            self.execute_overview_turn()
                        screen.force_redraw()
                        break
        finally:
            self.term.leave()


def supports_interactive_tui() -> bool:
    if os.environ.get("SUPER_JUICE_CLASSIC", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return False
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
    except (AttributeError, ValueError):
        return False
    if os.name == "nt":
        for stream in (sys.stdin, sys.stdout):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass
    encoding = getattr(sys.stdout, "encoding", "") or "utf-8"
    try:
        "█╔▶…".encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def run_interactive_tui() -> bool:
    term = TerminalIO()
    term.start()
    exited = False
    try:
        app = InteractiveApp(term, load_ui_settings(), persist=True)
        app.run()
        exited = True
    finally:
        term.stop()
    if exited:
        print("Exiting the program...")
    return exited


# ======================================================================
# Main Loop
# ======================================================================
def run_classic_main():
    while True:
        clear()
        print("Prototype: Super Juice INC. : Terminal Edition")
        print_status_bar()
        selection = prompt(
            "Select an option:\n"
            "1. Main Menu\n"
            "2. SuperCart\n"
            "3. Make Juice\n"
            "4. Sell\n"
            "5. Saves\n"
            "6. Staff\n"
            "7. Customers\n"
            "8. Settings\n"
            "9. Help\n"
            "10. Exit\n> "
        ).strip()
        clear()

        if is_exit_response(selection):
            print("Exiting the program...")
            break

        if selection == "1":
            show_main_menu()
            press_enter()
        elif selection == "2":
            supercart()
        elif selection == "3":
            make_juice()
        elif selection == "4":
            sell_juice()
        elif selection == "5":
            save_tab()
        elif selection == "6":
            staff_tab()
        elif selection == "7":
            customer_tab()
        elif selection == "8":
            settings_tab()
        elif selection == "9":
            help_tab()
        elif selection == "10":
            if prompt("Are you sure you want to exit? (y/n): ").strip().lower() == "y":
                print("Exiting the program...")
                break
        else:
            print("Invalid selection. Please try again.")
            press_enter()

        advance_world()


def main():
    if supports_interactive_tui():
        try:
            run_interactive_tui()
            return
        except TerminalError as exc:
            print(exc, file=sys.stderr)
    run_classic_main()


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        clear()
        print("Exiting the program...")
