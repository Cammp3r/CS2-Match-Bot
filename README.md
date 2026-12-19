# CS2 Match Bot

**English** | [Українська](README.uk.md) | [Русский](README.ru.md)

Step away from your PC while a **CS2 Premier** match is being found. The bot:

1. **Accepts the match**: it clicks "Accept" for you, in any client language.
2. **Votes for maps** in your priority order. It picks the best map nobody has taken yet and casts both votes on the "Pick 2 Maps" stage.
3. **Votes for the starting side** (CT or T).
4. **Messages you on Telegram** when the game starts, with the map and side, then **exits**.

It works with **any resolution and aspect ratio** (4:3, 16:9, 16:10) and **any client language**.

## Is it safe?

The bot **does not read game memory, inject anything or modify game files**. It takes screenshots of the CS2 window and clicks the mouse, just like a person or a mouse macro would. To detect that the game has started it uses
[Game State Integration](https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Game_State_Integration),
the official Valve feature that overlays and streaming tools rely on.

That said, **use it at your own risk**. Nobody can guarantee what Valve will or won't do. The bigger practical risk is not coming back in time: if the bot accepts a match and you're away when it starts, you get an abandon penalty.

## Installation

1. Install [Python 3.11+](https://www.python.org/downloads/). During setup tick **"Add python.exe to PATH"**.
2. Download this repository (`Code → Download ZIP`) and unzip it.
3. Run `install.bat` (or `pip install -r requirements.txt`).
4. Run `start.bat` once. It creates `config.toml` and installs a GSI config into your CS2 folder.
5. **Restart CS2** so it loads the GSI config. You only need to do this once.

## Configuration (`config.toml`)

```toml
map_priority = ["de_mirage", "de_nuke", "de_ancient", "de_dust2", "de_cache", "de_inferno", "de_anubis"]
side = "CT"          # "CT", "T" or "none"
```

- `map_priority`: maps from most to least wanted. The bot votes for the first map in the list that hasn't been picked.
- `side`: the side to vote for when your team gets to choose.

### Telegram (optional)

1. Message [@BotFather](https://t.me/BotFather), send `/newbot` and copy the **token**.
2. Put it into `config.toml` under `[telegram]` as `token = "..."`, and set `enabled = true`.
3. Send `/start` to your new bot in Telegram.
4. Run `python main.py --telegram-chatid` and put the printed `chat_id` into the config.
5. Test it: `python main.py --telegram-test`.

> Never publish your `config.toml`: it contains your token. It's already in `.gitignore`.

## Usage

1. Launch CS2 and open the Premier lobby.
2. Run `start.bat`.
3. Start the search and walk away. **Keep the CS2 window active**: don't minimize it or switch to another window. The bot only clicks inside the active CS2 window.
4. When the game starts, you'll get a Telegram message and the bot will close.

If a match fails because someone didn't accept, the bot keeps running and accepts the next one.

Emergency stop: **F8** (configurable).

## Troubleshooting

| Problem | Fix |
|---|---|
| "Screen capture is black" | In CS2: Settings → Video → Display Mode → **Fullscreen Windowed** |
| The bot doesn't see the button or the maps | Run `python main.py --test`, switch to CS2, then open `debug/test_capture_analyzed.png` |
| No "game started" message | Restart CS2 after the first bot run. Check that `gamestate_integration_cs2_match_bot.cfg` is in `...\Counter-Strike Global Offensive\game\csgo\cfg` |
| The bot can't find the CS2 folder | Set the path manually: `[gsi] cs2_cfg_dir` |
| Valve changed the map pool | Add a template for the new map (see below) |

The bot saves screenshots of every moment it clicked into `debug/`. Please attach them to bug reports.

### Adding a new map

```
python tools/add_map_template.py voting_screenshot.png de_overpass
```

Drag a box exactly along the card's white border and press Enter. Then add `de_overpass` to `map_priority`. Pull requests with new map templates are welcome.

## How it works

- **The Accept button** is found by color and shape: a bright mint rectangle in the center of the screen. That's why the client language doesn't matter.
- **Maps and sides** are found with image templates (`templates/`) and a multi-scale search. The UI scale is estimated from the size of the Accept button.
- **The voting stage** (Pick 1 Map / Pick 2 Maps / Pick 1 Map / Selecting Map / Pick Starting Team) is read from the green progress bar at the top of the screen.
- **Card state**: a green border means the map is already picked; a green thumbs-up in the center means your vote.
- **Game start** comes from GSI: CS2 itself sends the map and side to `127.0.0.1`.

```
main.py              main loop and voting logic
cs2bot/vision.py     screen recognition
cs2bot/winapi.py     CS2 window, screen capture, clicks
cs2bot/gsi.py        Game State Integration
cs2bot/telegram.py   notifications
templates/           map and side templates
tools/               helper scripts
```

## Requirements

- Windows 10/11
- Python 3.11+
- CS2 running in fullscreen, fullscreen windowed or windowed mode

## License

[MIT](LICENSE). This project is not affiliated with or endorsed by Valve Corporation. Counter-Strike is a trademark of Valve Corporation.
