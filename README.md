<p align="center">
  <img src="https://github.com/user-attachments/assets/b9f9fda3-e788-4be1-b8b2-4e3af0cb3f49" alt="Super Juice INC. icon" width="180">
</p>

# Super Juice INC.

A juice-company management game, playable in the terminal.

Buy fruit, make juice, set prices, and sell to customers. Hire chefs and
cashiers to automate production and sales, keep the shop open so customers
arrive, and watch your margins as wages and taxes come due every 30 turns.

**[Download the latest release](https://github.com/huangzh283/super_juice_inc/releases/latest)**
— no git required. Prefer to run from source? See [Run](#run).

## Run

Requires Python 3.10+. No third-party dependencies, no install step. Run the
game from this folder: `names.txt` and `saves/` are resolved relative to the
working directory.

### macOS and Linux

```sh
python3 terminal_prototype.py
```

### Windows

Use PowerShell or Command Prompt:

```bat
py terminal_prototype.py
```

## How to play

- **SuperCart** buys fruit.
- **Make Juice** turns fruit into stock.
- **Sell** sets prices or sells stock wholesale at 50% of retail while the
  shop is open.
- **Staff** hires chefs and cashiers, sets pay no lower than each role's base
  wage, and shows their status.
- **Settings** ends the month early, opens or closes the shop, or starts a new
  game.
- **Help** (option 9) shows prices, stock, costs, and wages in one screen.

Each action uses one turn, and a month is 30 turns. Months end automatically:
wages are paid and tax is charged on monthly profit (revenue minus ingredient
costs and staff wages), not on your bank balance. The tax rate rises from 10%
toward a 30% cap. If you cannot pay, the business goes bankrupt: cash, stock,
and ingredients are liquidated, the shop closes, and you can start a new game
from **Settings**.

Chefs prepare orders from inventory. If they are missing ingredients, they
create a purchase request you can approve or deny under **Staff > Staff Status**.

## Layout

| Path | Purpose |
| --- | --- |
| `terminal_prototype.py` | Playable terminal prototype |
| `names.txt` / `names.json` | Customer/staff name pools |
| `saves/` | Local JSON save slots (ignored by git) |

## License

MIT. See `LICENSE`.
