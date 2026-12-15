"""A fixed, hand-made test arena for build step 1. Step 2 replaces it with the random
generator. One quadrant is defined and rotated 4 times (4-way rotational symmetry)."""
import config
from game.sim.world import Building, Settings, World

# top-left quadrant buildings (x, y, w, h) in blocks; arena 140, center street 60..80
_QUADRANT = [
    (14, 14, 20, 20, 0),
    (48, 14, 12, 20, 1),
    (14, 48, 20, 12, 2),
    (50, 50, 8, 8, 3),
]


def _rotate(rect, size):
    """Rotate a rectangle 90 degrees clockwise about the arena center."""
    x, y, w, h, style = rect
    return (size - y - h, x, h, w, style)


def buildings(size=config.ARENA_SIZE):
    out = []
    rects = list(_QUADRANT)
    for k in range(4):
        for i, r in enumerate(rects):
            x, y, w, h, style = r
            out.append(Building(x, y, w, h, (style + k) % 4))
        rects = [_rotate(r, size) for r in rects]
    return out


def spawns(size=config.ARENA_SIZE):
    """Left, right, top, bottom: middle of each edge, facing the center."""
    import math
    i = config.SPAWN_INSET
    m = size / 2
    return [
        (i, m, 0.0),
        (size - i, m, math.pi),
        (m, i, math.pi / 2),
        (m, size - i, -math.pi / 2 % math.tau),
    ]


def make_world(settings=None):
    size = config.ARENA_SIZE
    return World(size, buildings(size), spawns(size), settings or Settings())
