<p align="center">
  <img src="https://github.com/user-attachments/assets/b9f9fda3-e788-4be1-b8b2-4e3af0cb3f49" alt="Super Juice INC. icon" width="180">
</p>

# Super Juice INC.

A juice-company management game, playable in the terminal.

Buy fruit, make juice, set prices, and sell to customers. Hire chefs and
cashiers to automate production and sales, keep the shop open so customers
arrive, and watch your margins as taxes and wages rise.

**[Download the latest release](https://github.com/huangzh283/super_juice_inc/releases/latest)**
— no git required. Prefer to run from source? See [Run](#run).

## Run

Requires Python 3.10+ and one dependency (`clear`). Run the game from this
folder: `names.txt` and `saves/` are resolved relative to the working directory.

### macOS and Linux

The commands are the same on both:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python terminal_prototype.py
```

### Windows

Use PowerShell or Command Prompt:

```bat
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python terminal_prototype.py
```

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
