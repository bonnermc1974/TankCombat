# Combat

A top-down tank combat game for Windows, inspired by the Atari 2600 tank duel. See
[COMBAT_GAME_DESIGN.md](COMBAT_GAME_DESIGN.md) for the full design.

## Run

```
pip install -r requirements.txt
python main.py              # fullscreen
python main.py --windowed   # 1280x720 window
python main.py --seed 4242 --size large   # a specific map (small / medium / large)
python main.py --remote-bots --netsim latency=100,jitter=20,loss=5   # network test on one PC
```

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
- **Step 4 (current):** moving AI: A* pathfinding, hunting, keeping range, dodging, cover,
  flanking, optional AI communication; AI speed and turn rate scale with level (50% .. 125%).
  Single player rounds: clear all AI tanks for a new map, score per kill, game over.
  Turning slowed to 120 deg/s; heading compass.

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
