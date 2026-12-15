"""All tunable numbers for Combat. Change values here to adjust the feel.

World units are "blocks" (design doc §7.1): one block is a third of a tank's width.
"""

# --- Simulation ----------------------------------------------------------------
TICK_RATE = 60                 # simulation ticks per second (fixed)
TICK = 1.0 / TICK_RATE
MAX_TICKS_PER_FRAME = 5        # cap so a stall can't cause a "spiral of death"

# --- Display -------------------------------------------------------------------
FULLSCREEN = True
WINDOWED_SIZE = (1280, 720)
MAX_FPS = 240                  # render cap; rendering is independent of TICK_RATE
ARENA_MARGIN_PX = 16           # gap above/below the square arena

# --- Tank geometry (blocks) ----------------------------------------------------
BLOCK = 1.0
TANK_LENGTH = 5.6              # hull length = one "tank length", the map unit
TANK_WIDTH = 2.8

# --- Arena / map generation (design doc §7) ------------------------------------
ARENA_SIZE = 140               # test map size (tests); real maps use MAP_SIZES
MAP_SIZES = {"small": 100, "medium": 140, "large": 168}   # blocks per side
MAP_SIZE_ORDER = ("small", "medium", "large")
DEFAULT_MAP_SIZE = "medium"
MAP_BUILDINGS = {"small": (12, 24), "medium": (20, 36), "large": (28, 48)}  # target range
STREET_WIDTH = 2.5 * TANK_LENGTH   # minimum gap between buildings / to the wall
MAP_GRID = 2                   # building positions and sizes snap to this many blocks
MAP_NEIGHBOR_CHANCE = 0.5      # share of buildings placed one street-width from another
SPAWN_INSET = 9.0              # spawn distance from the arena edge (blocks)
SPAWN_ZONE = (24, 28)          # clear zone at each spawn: depth from wall, width along wall
NAV_CLEARANCE = 3.2            # tank turning radius used by the reachability check

# --- Rules ---------------------------------------------------------------------
DEFAULT_RELOAD_S = 1.5
RELOAD_RANGE_S = (0.5, 5.0)
SHELL_RADIUS = 0.35
AI_WRECK_LIFETIME_S = 60.0
WRECK_FADE_S = 2.0

# --- Network (design doc §4) ---------------------------------------------------
SNAPSHOT_RATE = 30             # host -> client state updates per second
INTERP_DELAY_TICKS = 6         # remote tanks are drawn this far in the past (100 ms)
HOST_INPUT_BUFFER_MAX = 4      # if more client inputs queue up than this, the host catches up
LINK_TIMEOUT_S = 2.0           # no packets this long = connection lost (design doc §4.7)
RECONNECT_WINDOW_S = 30.0      # pause / ghost time allowed for a reconnect
DEFAULT_ROUNDS_TO_WIN = 5
COUNTDOWN_S = 3.0              # 3-2-1 before each round; inputs are ignored until it ends
ROUND_CLEAR_S = 2.5
AI_RESPAWN_S = (5.0, 20.0)     # multiplayer: AI tanks come back after a random delay            # pause after the last AI tank is destroyed
DISCOVERY_PORT = 41970
GAME_PORT = 41971

# --- AI (design doc §9) --------------------------------------------------------
# Chance that a shot is *meant* to hit, per level (against a Medium). On a miss roll the AI aims
# just off target. D41: both ends 25% below the first table (10% .. 99%), straight line between:
# 7.5% at level 1 .. 74.25% at level 10 (L5 37%).
AI_EASIEST, AI_HARDEST = 0.075, 0.7425
AI_ACCURACY = {lv: AI_EASIEST + (AI_HARDEST - AI_EASIEST) * (lv - 1) / 9 for lv in range(1, 11)}
AI_LEAD_FROM_LEVEL = 3         # from this level the AI leads moving targets (below: aims at you)
AI_TURN_LEAD_FROM_LEVEL = 8    # from this level the lead also accounts for the target turning
AI_AIM_PATIENCE_S = 0.75       # a "hit" shot that can't line up exactly fires anyway after this

# --- Colors --------------------------------------------------------------------
HUMAN_COLORS = ("red", "blue", "green", "white")
AI_COLOR = "ai"
