<p align="center">
  <img src="https://github.com/user-attachments/assets/b9f9fda3-e788-4be1-b8b2-4e3af0cb3f49" alt="Super Juice INC. icon" width="180">
</p>

# Super Juice INC.

A juice-company management game, playable in the terminal.

Buy fruit, make juice, set prices, and sell to customers. Hire chefs and
cashiers to automate production and sales, keep the shop open so customers
arrive, and watch your margins as wages and taxes come due every 30 turns.
Build the business to a **$2,000** balance to win.

**[Download the latest release](https://github.com/huangzh283/super_juice_inc/releases/latest)**
— no git required. Prefer to run from source? See [Run](#run).

## Interactive UI

Interactive terminals open a full-screen interface with a **Play / Settings /
Quit** title menu, a control-room hub, and in-UI screens for SuperCart, Make
Juice, Sell, Saves, Staff, Customers, Business, and Help. Use `W/S` or the
arrow keys to navigate, `Enter` to select, and `Esc` to go back.

Customize the theme under **Settings → Color Spectrum**, including live
hue/saturation/brightness sliders, four presets (`DEFAULT`, `OCEAN`, `SUNSET`,
`MONO`), and reset-one/reset-all controls. Settings persist in
`saves/ui_settings.json`. Fresh installs show a one-time welcome hint on Play.
The UI needs at least a 76x22 terminal. The Saves screen shows slot
balance/month and saved timestamps, and supports deleting a slot after
confirmation.

Prefer the original text menus? Run `SUPER_JUICE_CLASSIC=1 python3
terminal_prototype.py` (non-TTY/scripted runs also use classic mode).

## Screenshots

### Full-screen interface

Interactive terminals open the full-screen TUI shown below at 100x30.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/tui-title.png" alt="Super Juice INC. title screen"><br><b>Title menu</b> — Play, Settings, Quit</td>
    <td width="50%"><img src="docs/screenshots/tui-hub.png" alt="Control-room hub"><br><b>Control-room hub</b> — dashboard, shop floor, and actions</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/tui-supercart.png" alt="SuperCart screen"><br><b>SuperCart</b> — buy fruit and see cart totals before checkout</td>
    <td width="50%"><img src="docs/screenshots/tui-spectrum.png" alt="Color Spectrum screen with SUNSET preset"><br><b>Color Spectrum</b> — live palette editor with SUNSET preset</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/tui-welcome.png" alt="First-run welcome dialog"><br><b>Welcome hint</b> — shown once on a fresh install</td>
    <td width="50%"><img src="docs/screenshots/tui-saves.png" alt="Saves screen with timestamps and delete mode"><br><b>Saves</b> — slot summaries, timestamps, and delete flow</td>
  </tr>
</table>

### Classic text-mode interface

The screenshots below show the classic text-mode interface:

![Super Juice INC. main menu](docs/screenshots/main-menu.png)

The Main Menu status screen shows your goal, tax rate, month totals, unlocked
juices, supply budget, and juice prices:

![Main menu status screen](docs/screenshots/main-menu-status.png)

Buy fruit through **SuperCart**, add it to your cart, and check out:

![SuperCart shop](docs/screenshots/supercart-shop-empty.png)

![Three apples added to the SuperCart cart](docs/screenshots/supercart-added.png)

![SuperCart cart and checkout prompt](docs/screenshots/supercart-cart.png)

![Checkout complete with the balance updated](docs/screenshots/supercart-checkout.png)

<details>
<summary>Full SuperCart walkthrough</summary>

![SuperCart menu](docs/screenshots/supercart-menu.png)

![SuperCart shop before adding items](docs/screenshots/supercart-shop-empty.png)

![Typing apple in SuperCart](docs/screenshots/supercart-type-apple.png)

![Apple quantity prompt](docs/screenshots/supercart-quantity-prompt.png)

![Entering a quantity of 3](docs/screenshots/supercart-quantity-3.png)

![Three apples added to the cart](docs/screenshots/supercart-added.png)

![Exiting the SuperCart shop](docs/screenshots/supercart-exit.png)

![SuperCart cart with three apples and checkout prompt](docs/screenshots/supercart-cart.png)

![Checkout complete](docs/screenshots/supercart-checkout.png)

</details>

## Run

Requires Python 3.10+. No third-party dependencies, no install step. Run the
game from this folder: `names.txt` and `saves/` are resolved relative to the
working directory. Set `SUPER_JUICE_DATA_DIR` to use a different save/settings
directory.

### macOS and Linux

```sh
python3 terminal_prototype.py
```

### Windows

Use PowerShell or Command Prompt:

```bat
py terminal_prototype.py
```

## Play on your home LAN (optional, no sudo)

Run the host on this computer:

```sh
python3 lan_host.py
```

Then, from another Linux/macOS device on the same Wi-Fi:

```sh
python3 lan_join.py 192.168.x.x
```

The host prints the exact address and port to use. It opens a high port
(default `4000`) without sudo, runs the full-screen game in a PTY for each
connection, and passes the client's terminal size. Use `--bind 127.0.0.1` for
local-only testing, `--port` to change the port, `--max-clients` to cap
players, or `--game` to point at another copy of `terminal_prototype.py`.

This is for a trusted home network only: there is no authentication or
encryption. By default each player gets separate saves under
`saves/lan/<player-ip>`; pass `--shared-saves` to share this computer's
`saves/` and `ui_settings.json` instead. Resize the player's terminal to at
least 76x22 before connecting; the size is sent at connection time.
`lan_join.py` currently needs a Linux/macOS terminal (Windows can use WSL).

## How to play

- **SuperCart** buys fruit.
- **Make Juice** turns fruit into stock.
- **Sell** sets prices or sells stock wholesale at 50% of retail while the
  shop is open.
- **Staff** hires chefs and cashiers, sets pay no lower than each role's base
  wage, sets the monthly auto-supply budget, and shows their status.
- **Customers** shows waiting orders, patience, and each customer's willingness
  to pay.
- **Business** ends the month early, opens or closes the shop, or starts a new
  game.
- **Settings** controls color mode, the color spectrum theme, animations, quit
  confirmation, and key hints.
- **Help** shows prices, stock, costs, and wages in one screen.

Each action uses one turn, and a month is 30 turns. Months end automatically:
wages are paid and tax is charged on monthly profit (revenue minus ingredient
costs and staff wages), not on your bank balance. The tax rate rises from 10%
toward a 30% cap. If you cannot pay, the business goes bankrupt: cash, stock,
and ingredients are liquidated, the shop closes, and you can start a new game
from **Business**. Saves use format version 5; older saves still load.

Chefs prepare orders from inventory. They auto-buy missing ingredients up to
the monthly supply budget (default **$25**) and skip orders they cannot fund.
Set the budget to **$0** under **Staff** to switch to manual purchase requests,
which you approve or deny under **Staff > Staff Status**. Expert Chefs prepare
up to **2 orders per turn**; Intermediate Chefs prepare **1**.

You start with only apple juice in customer demand. Crafting a juice unlocks it
for future orders, and earlier recipes stay more common. A customer's
satisfaction raises their patience and willingness to pay, so prices above what
they will pay produce no sale. Reach **$2,000** to win; **Business > Start New
Game** starts over after a win or bankruptcy.

## Layout

| Path | Purpose |
| --- | --- |
| `terminal_prototype.py` | Playable terminal prototype |
| `lan_host.py` / `lan_join.py` | Optional no-sudo home-LAN host/client |
| `names.txt` / `names.json` | Customer/staff name pools |
| `saves/` | Local JSON save slots (ignored by git) |
| `docs/screenshots/` | Screenshots used in this README |

## License

MIT. See `LICENSE`.
