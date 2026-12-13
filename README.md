# Super Juice INC.

A juice-company management game, playable in the terminal.

Buy fruit, make juice, set prices, and sell to customers. Hire chefs and
cashiers to automate production and sales, keep the shop open so customers
arrive, and watch your margins as taxes and wages rise.

## Run

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python terminal_prototype.py
```

`names.txt` and `saves/` are read from the project directory, so run the game
from here.

## How to play

- **SuperCart** buys fruit.
- **Make Juice** turns fruit into stock.
- **Sell** sets prices or sells stock directly.
- **Staff** hires chefs and cashiers and shows their status.
- **Settings** opens or closes the shop and advances the month.
- **Help** (option 9) shows prices, stock, costs, and wages in one screen.

Chefs prepare orders from inventory. If they are missing ingredients, they
create a purchase request you can approve or deny under **Staff > Staff Status**.

## Layout

| Path | Purpose |
| --- | --- |
| `terminal_prototype.py` | Playable terminal prototype |
| `names.txt` / `names.json` | Customer/staff name pools |
| `requirements.txt` | Python dependency (`clear`) |
| `saves/` | Local JSON save slots (ignored by git) |

## License

MIT. See `LICENSE`.
