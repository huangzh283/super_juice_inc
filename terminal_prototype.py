# Imports
import json
import math
import os
import random
from collections import Counter
from pathlib import Path
from typing import Any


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

SAVE_DIRECTORY = Path(__file__).resolve().parent / "saves"
SAVE_DIRECTORY.mkdir(exist_ok=True)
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


def press_enter(message="Press Enter to continue..."):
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
# Main Loop
# ======================================================================
def main():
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

if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        clear()
        print("Exiting the program...")