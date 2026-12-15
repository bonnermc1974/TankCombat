"""Random, seeded, 4-way rotationally symmetric arena generator (design doc §7.2).

The same seed and size always give the same map, so the host only has to send the seed.
"""
from dataclasses import dataclass
import math
import random

import config
from game.sim import geom
from game.sim.world import Building, Settings, World

ROOF_STYLES = 4


@dataclass
class MapData:
    seed: int
    size_name: str
    size: int
    buildings: list
    spawns: list
    attempts: int = 1


# --- geometry helpers (rects are (x, y, w, h) tuples) ------------------------------

def rotate_rect(r, size):
    """90 degrees clockwise about the arena center."""
    x, y, w, h = r
    return (size - y - h, x, h, w)


def orbit(r, size):
    """The rect and its 3 rotated copies, without duplicates (a centered square is 1 rect)."""
    out = [r]
    for _ in range(3):
        nxt = rotate_rect(out[-1], size)
        if nxt not in out:
            out.append(nxt)
    return out


def gap(a, b):
    """Distance between two rects: negative if they overlap, 0 if touching."""
    gx = max(b[0] - (a[0] + a[2]), a[0] - (b[0] + b[2]))
    gy = max(b[1] - (a[1] + a[3]), a[1] - (b[1] + b[3]))
    if gx > 0 and gy > 0:
        return math.hypot(gx, gy)
    return max(gx, gy)


def spawns(size):
    i = config.SPAWN_INSET
    m = size / 2
    return [(i, m, 0.0), (size - i, m, math.pi), (m, i, math.pi / 2),
            (m, size - i, 3 * math.pi / 2)]


def spawn_zones(size):
    depth, width = config.SPAWN_ZONE
    left = (0, size / 2 - width / 2, depth, width)
    return orbit(left, size)


def _edge_ok(r, size, street):
    x, y, w, h = r
    for d in (x, y, size - (x + w), size - (y + h)):
        if d < 0 or (0 < d < street):
            return False
    return True


def _fits(r, placed, size, street):
    if not _edge_ok(r, size, street):
        return False
    for z in spawn_zones(size):
        if gap(r, z) < 0:
            return False
    for p in placed:
        if gap(r, p) < street - 1e-9:
            return False
    return True


def _add_orbit(r, placed, size, street):
    """Add r with its rotated copies if all of them fit. Returns True on success."""
    copies = orbit(r, size)
    for i, c in enumerate(copies):
        if not _fits(c, placed + copies[:i], size, street):
            return False
    placed.extend(copies)
    return True


# --- building shapes -----------------------------------------------------------------

def _snap(v, grid=config.MAP_GRID):
    return int(round(v / grid)) * grid


def _random_dims(rng):
    kind = rng.random()
    if kind < 0.15:                     # small hut / garage
        w, h = rng.randint(6, 10), rng.randint(6, 10)
    elif kind < 0.55:                   # mid-size building
        w, h = rng.randint(12, 22), rng.randint(10, 18)
    elif kind < 0.80:                   # long warehouse
        w, h = rng.randint(22, 36), rng.randint(8, 14)
    else:                               # big block
        w, h = rng.randint(18, 28), rng.randint(16, 24)
    if rng.random() < 0.5:
        w, h = h, w
    return max(4, _snap(w)), max(4, _snap(h))


def _place_blocker(rng, placed, size, street):
    """A building that cuts the straight lines between opposite spawns (design doc §7.2)."""
    m = size / 2
    depth = config.SPAWN_ZONE[0]
    for _ in range(50):
        if rng.random() < 0.4:
            side = _snap(rng.randint(10, 22))
            x = m - side / 2
            if _add_orbit((x, x, side, side), placed, size, street):
                return True
        else:
            w = _snap(rng.randint(6, 16))
            h = _snap(rng.randint(12, 24))
            x = _snap(rng.uniform(depth + street * 0.5, m - street / 2 - w))
            y = _snap(m - rng.uniform(3, h - 3))
            if y >= m or y + h <= m:
                continue
            if _add_orbit((x, y, w, h), placed, size, street):
                return True
    return False


def _try_layout(rng, size_name, size):
    street = config.STREET_WIDTH
    lo, hi = config.MAP_BUILDINGS[size_name]
    target = rng.randint(lo, hi)
    placed = []
    if not _place_blocker(rng, placed, size, street):
        return None
    tries = 0
    while len(placed) < target and tries < 1500:
        tries += 1
        w, h = _random_dims(rng)
        if placed and rng.random() < config.MAP_NEIGHBOR_CHANCE:
            # line up one street-width from an existing building: city-like streets
            p = rng.choice(placed)
            d = street + rng.choice((0, 0, 2, 4))
            side = rng.randrange(4)
            if side == 0:
                x, y = p[0] - d - w, p[1] + rng.uniform(-h + 4, p[3] - 4)
            elif side == 1:
                x, y = p[0] + p[2] + d, p[1] + rng.uniform(-h + 4, p[3] - 4)
            elif side == 2:
                x, y = p[0] + rng.uniform(-w + 4, p[2] - 4), p[1] - d - h
            else:
                x, y = p[0] + rng.uniform(-w + 4, p[2] - 4), p[1] + p[3] + d
            x = min(max(0, _snap(x)), size - w)
            y = min(max(0, _snap(y)), size - h)
        else:
            x = _snap(rng.uniform(0, size - w))
            y = _snap(rng.uniform(0, size - h))
        # pull buildings that are nearly against the wall onto it (no useless slivers)
        if x < street:
            x = 0
        elif size - (x + w) < street:
            x = size - w
        if y < street:
            y = 0
        elif size - (y + h) < street:
            y = size - h
        _add_orbit((x, y, w, h), placed, size, street)
    if len(placed) < lo:
        return None
    return placed


# --- checks ----------------------------------------------------------------------------

def spawn_lines_blocked(rects, size):
    """True if every pair of spawns is separated by a building along 3 parallel lines."""
    pts = spawns(size)
    off = config.TANK_WIDTH / 2
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            (x0, y0, _), (x1, y1, _) = pts[i], pts[j]
            dx, dy = x1 - x0, y1 - y0
            n = math.hypot(dx, dy)
            px, py = -dy / n, dx / n
            for o in (-off, 0.0, off):
                a = (x0 + px * o, y0 + py * o)
                b = (x1 + px * o, y1 + py * o)
                if not any(geom.segment_aabb(a[0], a[1], b[0], b[1], *r) is not None
                           for r in rects):
                    return False
    return True


def free_grid(rects, size, clearance=config.NAV_CLEARANCE):
    """1-block grid: True where a tank's center can be (clearance from walls and buildings)."""
    n = int(size)
    free = [[True] * n for _ in range(n)]
    c = clearance
    for j in range(n):
        cy = j + 0.5
        for i in range(n):
            cx = i + 0.5
            if cx < c or cy < c or cx > size - c or cy > size - c:
                free[j][i] = False
    for (x, y, w, h) in rects:
        i0, i1 = max(0, int(x - c)), min(n - 1, int(x + w + c) + 1)
        j0, j1 = max(0, int(y - c)), min(n - 1, int(y + h + c) + 1)
        for j in range(j0, j1 + 1):
            cy = j + 0.5
            dy = max(y - cy, 0.0, cy - (y + h))
            for i in range(i0, i1 + 1):
                cx = i + 0.5
                dx = max(x - cx, 0.0, cx - (x + w))
                if dx * dx + dy * dy < c * c:
                    free[j][i] = False
    return free


def reachability_ok(rects, size):
    """All spawns connected, and no free area that can't be reached (no pockets)."""
    free = free_grid(rects, size)
    n = len(free)
    sp = spawns(size)
    sx, sy = int(sp[0][0]), int(sp[0][1])
    if not free[sy][sx]:
        return False
    seen = [[False] * n for _ in range(n)]
    seen[sy][sx] = True
    stack = [(sx, sy)]
    count = 0
    while stack:
        i, j = stack.pop()
        count += 1
        for ni, nj in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if 0 <= ni < n and 0 <= nj < n and free[nj][ni] and not seen[nj][ni]:
                seen[nj][ni] = True
                stack.append((ni, nj))
    total = sum(row.count(True) for row in free)
    if count != total:
        return False
    return all(seen[int(y)][int(x)] for x, y, _ in sp)


# --- entry points ------------------------------------------------------------------------

def generate(seed, size_name=config.DEFAULT_MAP_SIZE):
    size = config.MAP_SIZES[size_name]
    rng = random.Random(f"combat-map/{size_name}/{seed}")
    rects = None
    attempts = 0
    while attempts < 500:
        attempts += 1
        rects = _try_layout(rng, size_name, size)
        if rects and spawn_lines_blocked(rects, size) and reachability_ok(rects, size):
            break
    else:
        raise RuntimeError(f"map generation failed for seed {seed}")
    # each copy gets its own roof style and detail seed
    buildings = [Building(x, y, w, h, rng.randrange(ROOF_STYLES), rng.randrange(1 << 30))
                 for (x, y, w, h) in rects]
    return MapData(seed, size_name, size, buildings, spawns(size), attempts)


def make_world(mapdata, settings=None):
    return World(mapdata.size, mapdata.buildings, mapdata.spawns, settings or Settings())
