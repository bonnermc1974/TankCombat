# Combat

A top-down tank combat game for Windows, inspired by the Atari 2600 tank duel. See
[COMBAT_GAME_DESIGN.md](COMBAT_GAME_DESIGN.md) for the full design.

## Run

```
pip install -r requirements.txt     # pygame-ce (see below)
python main.py              # fullscreen
python main.py --windowed   # 1280x720 window
python main.py --seed 4242 --size large   # a specific map (small / medium / large)
python main.py --remote-bots --netsim latency=100,jitter=20,loss=5   # network test on one PC
```

The game uses **pygame-ce**, the community-maintained fork of pygame (same `import pygame`,
wheels for current Python versions including 3.14). It can't be installed next to classic
pygame, because both install a `pygame` package: run `pip uninstall pygame` first.

## LAN play

```
python main.py --host                    # host: wait in the lobby, press Enter to start
python main.py --join                    # client: pick a game from the list (or type an IP)
python main.py --join 192.168.1.20       # client: join a host directly
```

Useful options: `--name Matt`, `--ai 1 --ai-level 3` (host: add AI tanks), `--rounds 3`
(round wins needed), `--size large`, `--windowed`.

**Testing with one person:** `--bot LEVEL` lets the AI drive that player. For example, host on
Windows and let the Linux box play against you:

```
Windows:  python main.py --host --windowed
Linux:    python3 main.py --join --bot 3 --windowed     # or --join <windows ip>
```

A bot host starts the match by itself once nobody new has joined for 3 seconds.

Two copies on one PC also work: `python main.py --host --windowed` in one terminal and
`python main.py --join 127.0.0.1 --windowed` in another.

**Firewall:** the first time you host, Windows asks whether to allow Python on networks: allow
**Private networks**. On Linux with `ufw`: `sudo ufw allow 41970:41975/udp`. Both machines must
be on the same subnet for the game list (broadcast); joining by IP works across subnets. Both
must run the same version of the game, or the host turns the client away with a message.

## Logs

Every run writes a log (the path is printed at startup), the last 20 are kept:

- Windows: `%APPDATA%\Combat\logs`
- Linux: `~/.local/share/Combat/logs`

They record joins, disconnects, pauses, rounds, a stats line every 10 s (fps, slowest frame,
network counters), slow frames, any crash with its traceback, and, if the game freezes for more
than 5 s, the exact place it was stuck. Send the logs from both machines after a problem.

## Test

```
python -m unittest discover tests
```

## Build status

Built in steps.

- **Step 1:** fixed 60 Hz simulation separate from rendering, one player tank, three scripted
  target tanks, collisions, shells, reload, wrecks.
- **Step 2:** random seeded maps with 4-way symmetry in 3 sizes, textured ground,
  four roof styles, tank art polish.
- **Step 3:** network layer. The game runs as host + clients in one process
  (LocalTransport) with the network simulator on every link; client-side prediction and
  reconciliation, interpolation, reliable events, version check. Target tanks can join as
  virtual remote players. AI aiming with per-level accuracy (10% at level 1 ... 99% at 10).
- **Step 4:** moving AI: A* pathfinding, hunting, keeping range, dodging, cover,
  flanking, optional AI communication; AI speed and turn rate scale with level (50% .. 125%).
  Single player rounds: clear all AI tanks for a new map, score per kill, game over.
  Turning slowed to 120 deg/s; heading compass.
- **Step 5 (current):** LAN play over UDP: discovery (host broadcasts and answers, client
  searches), join by IP, lobby, version check, multiplayer rounds (last human standing, first
  to N wins, new map each round, AI respawns out of sight), battle results saved to
  `%APPDATA%\Combat\battles.json`. Disconnects: 2 players pause up to 30 s; 3+ players ghost
  mode up to 30 s; reconnect with a session token; host loss detected by clients.

| Key | Action |
|---|---|
| W / Up, S / Down | forward, reverse |
| A / Left, D / Right | turn left, turn right |
| Space | fire |
| R | restart this map |
| N | new random map |
| M | map size: small / medium / large |
| F2 | AI behavior: hunt / aim only (no driving) / idle |
| F4 | target AI level 1-10 |
| F5 | network simulator preset: off / LAN / good internet / internet / bad |
| F6 | view the game as the next player (see what a remote player sees) |
| F7 | targets as virtual remote players on / off (network test sandbox) |
| F8 | AI communication on / off (shared sightings, flanking, +25% points) |
| F1 | collision boxes |
| F3 | debug overlay (fps, tick) |
| F11 | fullscreen / windowed |
| Esc | quit |
