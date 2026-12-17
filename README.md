# Combat

A top-down tank battle game for Windows: you against up to three AI tanks, or 2–4 players on a
LAN. Inspired by the Atari 2600 tank duel, rebuilt with modern-looking tanks, independent
turrets, full 360° driving and a new randomly generated city map every round.

![A single-player round: the green player tank has just destroyed an AI tank](docs/screenshots/battle.png)

## Play

**Windows, no Python needed:** run `Combat.exe` (build it with `python build.py`, see
[Building the exe](#building-the-exe)). The exe isn't code-signed, so the first time Windows
SmartScreen may say "Windows protected your PC": click **More info → Run anyway**. The first time
you host a LAN game, Windows asks whether to allow Combat on networks: allow **Private
networks**.

**From source** (Windows or Linux, tested with Python 3.12):

```
pip install -r requirements.txt
python main.py
```

The game uses **pygame-ce**, the maintained fork of pygame (same `import pygame`). It can't be
installed next to classic pygame: run `pip uninstall pygame` first.

## Controls

| Key | Action |
|---|---|
| W / S | drive forward / reverse |
| A / D | turn the hull |
| Left / Right arrows | turn the turret (the Tank Destroyer has none: aim with the hull) |
| Space | fire where the gun points |
| Esc | in-game menu (pauses single player) |
| F12 | screenshot to `Pictures\Combat` |
| F11 | fullscreen / windowed |

**Gamepad** (Xbox-style, plug in any time): the left stick turns the hull, the right stick or
D-pad turns the turret, the stick or triggers drive, A / RB / RT fire. Menus work with the
keyboard, the gamepad or the mouse.

## Tanks

![The four tanks: Small, Medium, Large and Tank Destroyer](docs/screenshots/tanks.png)

| | Armor | Damage | Speed | Turret | Reload | Plays like |
|---|---|---|---|---|---|---|
| **Small** | 50 | 34 | very fast | 200°/s | 0.6 s | hit and run; best for skilled players |
| **Medium** | 100 | 100 | medium | 90°/s | 1.5 s | the all-rounder; good for beginners |
| **Large** | 300 | 150 | slow | 30°/s | 3.75 s | takes 3 Medium hits; don't let a Small get behind you |
| **Tank Destroyer** | 68 | 200 | medium | none | 1.8 s | one-shots anything but a Large; aim with the hull |

Reload times are at the default 1.5 s setting. In AI-against-AI tests, every pairing of tank
types wins between 40% and 65% of duels.

## Game modes

**Single player:** you against 1–3 AI tanks. Destroy them all to clear the round and get a new
map; you don't respawn, so one loss ends the game. With **Progressive levels** (on by default)
the AI starts at level 1 and goes up one level each round. Turn it off to set each AI tank's
level (1–10) and vehicle yourself. Points per kill go up with the AI level, faster reload and AI
communication. The best 10 scores are kept.

| Main menu and high scores | Single-player setup |
|---|---|
| ![Main menu with high scores](docs/screenshots/menu.jpg) | ![Setup screen with progressive levels](docs/screenshots/setup.png) |

**LAN:** one player chooses **Host Network Game**, the others **Join Network Game** and pick the
game from the list, or type the host's IP. Everyone chooses their tank in the lobby with
Left / Right, then the host presses Enter. The last tank standing wins the round, and the first
to win the set number of rounds (default 5) wins the match. The host can add AI tanks. A player
who drops out has 30 seconds to come back: the game pauses if there were two players, and with
three or more their tank stays as a "ghost".

| LAN lobby | Game over |
|---|---|
| ![LAN lobby with tank choice](docs/screenshots/lobby.png) | ![Game over screen with stats](docs/screenshots/game-over.png) |

After every game you get the stats: shots, accuracy, longest hit, distance driven, best kill
streak and, on a LAN, each player's nemesis and favorite target.

## Settings and saved data

Settings: player name, fullscreen, volumes, gamepad options, game port and debug options. The
game remembers settings and your last setup.

Saved data (settings, high scores, battle results, logs) is in `%APPDATA%\Combat` on Windows and
`~/.local/share/Combat` on Linux. A new exe or a code update keeps it. Set the
`COMBAT_DATA_DIR` environment variable to use another folder, for example for two copies with
their own settings on one PC.

## LAN details

Both machines must run the same game version; otherwise the host turns the client away with a
message. The game list uses broadcast, so it works only on one subnet. Joining by IP works across
subnets. The game uses UDP ports 41970–41975 (41971 for games; change it in Settings). On Linux
with `ufw`: `sudo ufw allow 41970:41975/udp`.

Command-line options for quicker testing:

```
python main.py --host                    # host: wait in the lobby, Enter starts
python main.py --join                    # search the LAN for games
python main.py --join 192.168.1.20       # join a host directly
python main.py --quick                   # straight into single player with the last setup
python main.py --windowed                # a 1280x720 window for this run
python main.py --host --ai 1 --ai-level 3 --rounds 3 --size large --name Alex
```

`Combat.exe` takes the same options.

**Testing alone:** `--bot LEVEL` lets the AI drive your tank. A bot host starts by itself once
nobody new has joined for 3 seconds. For example `python main.py --host --windowed` on one PC
and `python main.py --join --bot 3 --windowed` on another. Two copies on one PC work too: join
`127.0.0.1`.

## Debug keys

In game, F1 shows collision boxes and F3 the debug overlay (fps, ping vs input lag, snapshots,
packet rates). These keys work in single player, and the host has some of them too:

| Key | Action |
|---|---|
| R / N / M | restart this map / new random map / next map size |
| F2 | AI behavior: hunt / aim only / idle |
| F4 | AI level 1–10 |
| F5 | network simulator: off / LAN / good internet / internet / bad |
| F6 | view the game as the next player |
| F7 | AI tanks join as simulated remote players |
| F8 | AI communication on / off |

`python main.py --remote-bots --netsim latency=100,jitter=20,loss=5` tests networking on one PC.

## Logs

Every run writes a log to the `logs` folder in the data folder, and the last 20 are kept. A log
records joins, disconnects, rounds, a stats line every 10 s, slow frames, any crash with its
traceback, and, if the game freezes for more than 5 seconds, exactly where it was stuck. After a
problem, send the logs from every machine.

## Building the exe

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python build.py              # dist\Combat.exe, one file (~16 MB)
python build.py --onedir     # dist\Combat\ folder instead (starts faster)
```

Build in a virtual environment, as above, so the exe gets pygame-ce even if classic pygame is
installed globally. `build.py` generates the icon from the game's own tank art and puts the
splash picture inside the exe. Settings and scores are not in the exe. On Linux the same
commands build a Linux executable (not yet tested).

## Development

```
python -m unittest discover tests
```

The design, the requirements and every decision (D1–D44) are in
[COMBAT_GAME_DESIGN.md](COMBAT_GAME_DESIGN.md). The code is in `game/`:

| Folder | Contents |
|---|---|
| `sim` | the fixed 60 Hz simulation |
| `net` | the host, clients, LAN transport, discovery and rules |
| `ai` | pathfinding, aiming and levels |
| `client` | drawing, sound, input, menus |
| `content` | vehicle stats |

The game was built in steps:

1. A fixed 60 Hz simulation separate from drawing, with tanks, shells and wrecks.
2. Random 4-way symmetric city maps in three sizes.
3. The network layer, with prediction, reconciliation and a network simulator.
4. Moving AI with 10 levels, pathfinding, flanking and optional team communication.
5. LAN play over UDP, with discovery, a lobby, rounds, reconnects and ghost mode.
6. Menus, settings, sound, gamepads, high scores and battle stats. Tank sizes, turrets, the
   Tank Destroyer, easier AI with progressive levels, and choosing a tank in the lobby came after
   this step.
7. A stand-alone Windows exe built with PyInstaller.

Version 0.4.0, protocol 4.
