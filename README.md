<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="Super Juice INC. icon: a full juice glass in a terminal">
  <rect width="512" height="512" rx="116" fill="#1F6FEB"/>
  <img width="512" height="512" alt="icon-github" src="https://github.com/user-attachments/assets/b9f9fda3-e788-4be1-b8b2-4e3af0cb3f49" />

  # Super Juice INC.

A juice-company management game, playable in the terminal.

Buy fruit, make juice, set prices, and sell to customers. Hire chefs and
cashiers to automate production and sales, keep the shop open so customers
arrive, and watch your margins as taxes and wages rise.


  <g transform="translate(-6,-10) rotate(15 256 250)">

  <defs>
    <clipPath id="glass">
      <path d="M176 158 L336 158 Q350 158 349 172 L336 378 Q334 402 310 402
               L202 402 Q178 402 176 378 L163 172 Q162 158 176 158 Z"/>
    </clipPath>
  </defs>

  <!-- juice fills the glass -->
  <g clip-path="url(#glass)">
    <rect x="150" y="150" width="212" height="260" fill="#FF9F1C"/>
    <rect x="150" y="171" width="212" height="12" fill="#FFC266"/>
    <rect x="150" y="183" width="212" height="5" fill="#FFB84D"/>
  </g>

  <!-- straw, visible above and inside the juice -->
  <g transform="rotate(11 316 150)">
    <rect x="304" y="56" width="26" height="262" rx="13" fill="#F3E9D2"/>
    <rect x="304" y="56" width="9" height="262" rx="4.5" fill="#D9CDB2"/>
    <rect x="304" y="168" width="26" height="8" fill="#E7DCC4" opacity="0.6"/>
  </g>

  <!-- glass outline -->
  <path d="M176 158 L336 158 Q350 158 349 172 L336 378 Q334 402 310 402
           L202 402 Q178 402 176 378 L163 172 Q162 158 176 158 Z"
        fill="none" stroke="#FFFFFF" stroke-width="17"
        stroke-linejoin="round"/>

  <!-- rounded rim -->
  <rect x="147" y="147" width="218" height="24" rx="12" fill="#FFFFFF"/>

  <!-- glass highlight -->
  <path d="M190 196 L183 356" stroke="#FFFFFF" stroke-width="10"
        stroke-linecap="round" opacity="0.22"/>

  </g>
</svg>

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
