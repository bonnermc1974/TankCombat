"""Pre-renders the static arena: textured ground, curbs, shadows and roofs (design doc §7.3).
Built once per map; everything comes from the map seed so every machine draws the same."""
import math
import random

import pygame


def _mix(a, b, t):
    return tuple(max(0, min(255, round(a[i] + (b[i] - a[i]) * t))) for i in range(3))


def _shade(c, f):
    return tuple(max(0, min(255, round(v * f))) for v in c)


def _jitter(rng, c, amount):
    d = rng.randint(-amount, amount)
    return tuple(max(0, min(255, v + d)) for v in c)


# --- grain -------------------------------------------------------------------------------
# A small noise texture made once per run and blended over large areas in one blit. This
# replaced per-pixel loops that made a map take ~1 s to draw on slower machines.
_GRAIN = {}


def _grain_tiles(size=96):
    if "dark" not in _GRAIN:
        rng = random.Random(1234)
        dark = pygame.Surface((size, size))
        lite = pygame.Surface((size, size))
        dark.fill((255, 255, 255))
        lite.fill((0, 0, 0))
        for _ in range(size * size // 3):
            v = rng.randint(200, 250)
            dark.set_at((rng.randrange(size), rng.randrange(size)), (v, v, v))
        for _ in range(size * size // 6):
            v = rng.randint(6, 26)
            lite.set_at((rng.randrange(size), rng.randrange(size)), (v, v, v))
        _GRAIN["dark"], _GRAIN["lite"] = dark, lite
    return _GRAIN["dark"], _GRAIN["lite"]


def apply_grain(surf, rect=None, strength=1):
    """Darken and lighten random pixels across `rect` (default: the whole surface)."""
    dark, lite = _grain_tiles()
    rect = pygame.Rect(rect) if rect else surf.get_rect()
    tw, th = dark.get_size()
    clip = surf.get_clip()
    surf.set_clip(rect.clip(clip) if clip else rect)
    for _ in range(strength):
        for y in range(rect.top, rect.bottom, th):
            for x in range(rect.left, rect.right, tw):
                surf.blit(dark, (x, y), special_flags=pygame.BLEND_RGB_MULT)
                surf.blit(lite, (x, y), special_flags=pygame.BLEND_RGB_ADD)
    surf.set_clip(clip)


# --- ground ------------------------------------------------------------------------------

GROUND_PATCHES = [(118, 102, 78), (98, 94, 86), (128, 114, 88), (108, 96, 76), (90, 88, 82)]


def _soft_noise(rng, side, cells, colors, alpha=255):
    n = max(2, cells)
    small = pygame.Surface((n, n))
    for j in range(n):
        for i in range(n):
            small.set_at((i, j), _jitter(rng, rng.choice(colors), 6))
    big = pygame.transform.smoothscale(small, (side, side))
    if alpha < 255:
        big.set_alpha(alpha)
    return big


def draw_ground(surf, rng, k, buildings):
    side = surf.get_width()
    surf.blit(_soft_noise(rng, side, side // 60 + 3, GROUND_PATCHES), (0, 0))
    surf.blit(_soft_noise(rng, side, side // 14 + 3, GROUND_PATCHES, 70), (0, 0))

    # fine grain
    apply_grain(surf)

    # worn asphalt seams / cracks
    for _ in range(int(side * side / (k * k) / 120)):
        x, y = rng.uniform(0, side), rng.uniform(0, side)
        a = rng.uniform(0, math.tau)
        col = (62, 58, 52)
        for _ in range(rng.randint(4, 12)):
            nx = x + math.cos(a) * k * rng.uniform(0.4, 1.0)
            ny = y + math.sin(a) * k * rng.uniform(0.4, 1.0)
            pygame.draw.line(surf, col, (x, y), (nx, ny), 1)
            x, y = nx, ny
            a += rng.uniform(-0.7, 0.7)

    # oil stains
    for _ in range(int(side * side / (k * k) / 900) + 2):
        w = rng.uniform(1.0, 3.0) * k
        h = w * rng.uniform(0.5, 0.9)
        s = pygame.Surface((int(w) + 2, int(h) + 2), pygame.SRCALPHA)
        pygame.draw.ellipse(s, (30, 28, 26, rng.randint(40, 80)), s.get_rect())
        surf.blit(s, (rng.uniform(0, side), rng.uniform(0, side)))

    # stones
    for _ in range(int(side * side / (k * k) / 6)):
        x, y = rng.randrange(side), rng.randrange(side)
        r = max(1, round(rng.uniform(0.08, 0.22) * k))
        c = _jitter(rng, rng.choice(((150, 140, 120), (80, 74, 64), (130, 124, 112))), 10)
        pygame.draw.circle(surf, c, (x, y), r)

    # faint tire tracks: pairs of parallel lines along gentle curves
    for _ in range(int(side / (k * 18)) + 3):
        x, y = rng.uniform(0, side), rng.uniform(0, side)
        a = rng.uniform(0, math.tau)
        sep = 1.1 * k
        tr = pygame.Surface((side, side), pygame.SRCALPHA)
        col = (40, 36, 30, 34)
        for _ in range(rng.randint(15, 40)):
            step = k * 1.0
            nx, ny = x + math.cos(a) * step, y + math.sin(a) * step
            px, py = -math.sin(a) * sep, math.cos(a) * sep
            for s in (-1, 1):
                pygame.draw.line(tr, col, (x + px * s, y + py * s), (nx + px * s, ny + py * s),
                                 max(1, int(k * 0.5)))
            x, y = nx, ny
            a += rng.uniform(-0.12, 0.12)
        surf.blit(tr, (0, 0))

    # dry grass tufts along building walls and the arena wall
    edges = []
    for b in buildings:
        for _ in range(int((b.w + b.h) / 4)):
            side_i = rng.randrange(4)
            if side_i == 0:
                edges.append((b.x + rng.uniform(0, b.w), b.y - rng.uniform(0.8, 1.6)))
            elif side_i == 1:
                edges.append((b.x + rng.uniform(0, b.w), b.y + b.h + rng.uniform(0.8, 1.6)))
            elif side_i == 2:
                edges.append((b.x - rng.uniform(0.8, 1.6), b.y + rng.uniform(0, b.h)))
            else:
                edges.append((b.x + b.w + rng.uniform(0.8, 1.6), b.y + rng.uniform(0, b.h)))
    size_b = side / k
    for _ in range(int(size_b / 3)):
        t = rng.uniform(0, size_b)
        edges += [(t, rng.uniform(0.3, 1.2)), (t, size_b - rng.uniform(0.3, 1.2)),
                  (rng.uniform(0.3, 1.2), t), (size_b - rng.uniform(0.3, 1.2), t)]
    for (bx, by) in edges:
        if rng.random() < 0.45:
            continue
        cx, cy = bx * k, by * k
        for _ in range(rng.randint(3, 7)):
            col = _jitter(rng, rng.choice(((122, 120, 70), (104, 104, 60), (140, 128, 80))), 8)
            ox, oy = rng.uniform(-0.5, 0.5) * k, rng.uniform(-0.5, 0.5) * k
            a = rng.uniform(-2.4, -0.7)
            ln = rng.uniform(0.3, 0.7) * k
            pygame.draw.line(surf, col, (cx + ox, cy + oy),
                             (cx + ox + math.cos(a) * ln, cy + oy + math.sin(a) * ln), 1)


# --- buildings ----------------------------------------------------------------------------

def _px_rect(b, k):
    x0, y0 = round(b.x * k), round(b.y * k)
    x1, y1 = round((b.x + b.w) * k), round((b.y + b.h) * k)
    return pygame.Rect(x0, y0, x1 - x0, y1 - y0)


def draw_curbs_and_shadows(surf, buildings, k):
    curb = int(max(2, k * 0.55))
    for b in buildings:
        r = _px_rect(b, k).inflate(curb * 2, curb * 2)
        pygame.draw.rect(surf, (148, 144, 134), r)
        pygame.draw.rect(surf, (118, 114, 106), r, 1)
    off = int(k * 0.9)
    for b in buildings:
        r = _px_rect(b, k)
        s = pygame.Surface((r.w, r.h), pygame.SRCALPHA)
        s.fill((0, 0, 0, 105))
        surf.blit(s, (r.x + off, r.y + off))


def _edges(surf, r, k, light, dark):
    t = max(1, int(k * 0.28))
    pygame.draw.rect(surf, dark, r, t)
    pygame.draw.line(surf, light, r.topleft, (r.right - 1, r.top), t)
    pygame.draw.line(surf, light, r.topleft, (r.left, r.bottom - 1), t)


def _roof_tiled(surf, r, k, rng):
    base = rng.choice(((166, 86, 60), (150, 74, 52), (94, 100, 112), (126, 92, 66)))
    lit, shade = _shade(base, 1.1), _shade(base, 0.82)
    line_col = _shade(base, 0.68)
    horizontal = r.w >= r.h          # ridge along the long side
    if horizontal:
        mid = r.y + r.h // 2
        a = pygame.Rect(r.x, r.y, r.w, mid - r.y)
        b = pygame.Rect(r.x, mid, r.w, r.bottom - mid)
    else:
        mid = r.x + r.w // 2
        a = pygame.Rect(r.x, r.y, mid - r.x, r.h)
        b = pygame.Rect(mid, r.y, r.right - mid, r.h)
    pygame.draw.rect(surf, lit, a)
    pygame.draw.rect(surf, shade, b)
    row = max(3, int(k * 0.7))
    tick = max(3, int(k * 0.9))
    for half, col in ((a, _shade(lit, 0.8)), (b, _shade(shade, 0.8))):
        if horizontal:
            for i, yy in enumerate(range(half.y + row, half.bottom, row)):
                pygame.draw.line(surf, col, (half.x, yy), (half.right - 1, yy), 1)
                start = half.x + (tick // 2 if i % 2 else 0)
                for xx in range(start, half.right, tick):
                    pygame.draw.line(surf, col, (xx, yy - row + 1), (xx, yy), 1)
        else:
            for i, xx in enumerate(range(half.x + row, half.right, row)):
                pygame.draw.line(surf, col, (xx, half.y), (xx, half.bottom - 1), 1)
                start = half.y + (tick // 2 if i % 2 else 0)
                for yy in range(start, half.bottom, tick):
                    pygame.draw.line(surf, col, (xx - row + 1, yy), (xx, yy), 1)
    cap = max(2, int(k * 0.35))
    if horizontal:
        pygame.draw.line(surf, _shade(base, 1.25), (r.x, mid), (r.right - 1, mid), cap)
    else:
        pygame.draw.line(surf, _shade(base, 1.25), (mid, r.y), (mid, r.bottom - 1), cap)
    # a chimney now and then
    if rng.random() < 0.6 and min(r.w, r.h) > k * 5:
        cw = max(3, int(k * 0.9))
        cx = rng.randint(r.x + cw, r.right - 2 * cw)
        cy = rng.randint(r.y + cw, r.bottom - 2 * cw)
        pygame.draw.rect(surf, (60, 56, 52), (cx + 2, cy + 2, cw, cw))
        pygame.draw.rect(surf, (128, 110, 96), (cx, cy, cw, cw))
        pygame.draw.rect(surf, (40, 38, 36), (cx + cw // 4, cy + cw // 4, cw // 2, cw // 2))
    _edges(surf, r, k, _shade(base, 1.25), line_col)


def _roof_industrial(surf, r, k, rng):
    base = rng.choice(((138, 142, 146), (112, 126, 142), (114, 130, 114), (148, 140, 128)))
    pygame.draw.rect(surf, base, r)
    light, dark = _shade(base, 1.18), _shade(base, 0.78)
    pitch = max(3, int(k * 0.45))
    ribs_vertical = r.w >= r.h       # ribs run across the long side
    if ribs_vertical:
        for xx in range(r.x + 1, r.right, pitch):
            pygame.draw.line(surf, light, (xx, r.y), (xx, r.bottom - 1), 1)
            pygame.draw.line(surf, dark, (xx + 1, r.y), (xx + 1, r.bottom - 1), 1)
    else:
        for yy in range(r.y + 1, r.bottom, pitch):
            pygame.draw.line(surf, light, (r.x, yy), (r.right - 1, yy), 1)
            pygame.draw.line(surf, dark, (r.x, yy + 1), (r.right - 1, yy + 1), 1)
    # skylight strips
    sky, frame = (176, 200, 212), (70, 80, 88)
    every = int(k * rng.uniform(4.5, 6.5))
    sw = max(3, int(k * 0.8))
    inset = int(k * 1.2)
    if ribs_vertical:
        for xx in range(r.x + every // 2, r.right - sw, every):
            rr = pygame.Rect(xx, r.y + inset, sw, r.h - 2 * inset)
            if rr.h > 0:
                pygame.draw.rect(surf, sky, rr)
                pygame.draw.rect(surf, frame, rr, 1)
    else:
        for yy in range(r.y + every // 2, r.bottom - sw, every):
            rr = pygame.Rect(r.x + inset, yy, r.w - 2 * inset, sw)
            if rr.w > 0:
                pygame.draw.rect(surf, sky, rr)
                pygame.draw.rect(surf, frame, rr, 1)
    # rust patches
    for _ in range(rng.randint(1, 4)):
        w = rng.uniform(1.0, 3.5) * k
        h = rng.uniform(0.8, 2.5) * k
        s = pygame.Surface((int(w) + 1, int(h) + 1), pygame.SRCALPHA)
        pygame.draw.ellipse(s, (136, 74, 40, rng.randint(50, 100)), s.get_rect())
        surf.blit(s, (rng.uniform(r.x, max(r.x, r.right - w)),
                      rng.uniform(r.y, max(r.y, r.bottom - h))))
    # roof vents
    for _ in range(rng.randint(0, 3)):
        vr = max(2, int(k * 0.4))
        vx = rng.randint(r.x + 2 * vr, max(r.x + 2 * vr, r.right - 2 * vr))
        vy = rng.randint(r.y + 2 * vr, max(r.y + 2 * vr, r.bottom - 2 * vr))
        pygame.draw.circle(surf, (60, 62, 64), (vx + 1, vy + 1), vr)
        pygame.draw.circle(surf, (170, 172, 172), (vx, vy), vr)
        pygame.draw.circle(surf, (90, 92, 94), (vx, vy), max(1, vr // 2))
    _edges(surf, r, k, light, _shade(base, 0.6))


def _ac_unit(surf, x, y, k, rng):
    w, h = int(k * rng.uniform(1.4, 2.0)), int(k * rng.uniform(1.0, 1.4))
    pygame.draw.rect(surf, (40, 40, 42), (x + 2, y + 2, w, h))
    pygame.draw.rect(surf, (182, 184, 182), (x, y, w, h))
    pygame.draw.rect(surf, (120, 122, 122), (x, y, w, h), 1)
    fr = max(2, int(min(w, h) * 0.35))
    pygame.draw.circle(surf, (70, 72, 74), (x + w - fr - 2, y + h // 2), fr)
    pygame.draw.circle(surf, (110, 112, 114), (x + w - fr - 2, y + h // 2), max(1, fr // 3))
    for i in range(3):
        gx = x + 2 + i * max(2, w // 8)
        pygame.draw.line(surf, (130, 132, 132), (gx, y + 2), (gx, y + h - 3), 1)


def _roof_flat(surf, r, k, rng):
    tar = _jitter(rng, (72, 72, 74), 6)
    pygame.draw.rect(surf, tar, r)
    # gravel speckle
    apply_grain(surf, r, strength=2)
    # parapet
    p = max(2, int(k * 0.6))
    pygame.draw.rect(surf, (126, 124, 118), r, p)
    pygame.draw.rect(surf, (54, 54, 56), r.inflate(-2 * p, -2 * p), 1)
    inner = r.inflate(-2 * p - 4, -2 * p - 4)
    # AC units and vents
    for _ in range(rng.randint(1, max(1, int(r.w * r.h / (k * k) / 40)) + 1)):
        if inner.w < k * 2.5 or inner.h < k * 2:
            break
        x = rng.randint(inner.x, inner.right - int(k * 2.2))
        y = rng.randint(inner.y, inner.bottom - int(k * 1.6))
        _ac_unit(surf, x, y, k, rng)
    for _ in range(rng.randint(1, 4)):
        if inner.w < 4 or inner.h < 4:
            break
        vx, vy = rng.randint(inner.x, inner.right), rng.randint(inner.y, inner.bottom)
        pygame.draw.circle(surf, (36, 36, 38), (vx, vy), max(1, int(k * 0.25)))
    if inner.w > k * 3 and inner.h > k * 3:
        hs = max(3, int(k * 1.0))
        hx = rng.randint(inner.x, inner.right - hs)
        hy = rng.randint(inner.y, inner.bottom - hs)
        pygame.draw.rect(surf, (104, 100, 92), (hx, hy, hs, hs))
        pygame.draw.rect(surf, (60, 58, 54), (hx, hy, hs, hs), 1)
    _edges(surf, r, k, (150, 148, 142), (46, 46, 48))


def _roof_concrete(surf, r, k, rng):
    base = _jitter(rng, (160, 156, 146), 8)
    pygame.draw.rect(surf, base, r)
    seam = _shade(base, 0.82)
    step = max(4, int(k * 3))
    for xx in range(r.x + step, r.right, step):
        pygame.draw.line(surf, seam, (xx, r.y), (xx, r.bottom - 1), 1)
    for yy in range(r.y + step, r.bottom, step):
        pygame.draw.line(surf, seam, (r.x, yy), (r.right - 1, yy), 1)
    # water stains
    for _ in range(rng.randint(1, 3)):
        w = rng.uniform(1.5, 4.0) * k
        h = rng.uniform(1.0, 3.0) * k
        s = pygame.Surface((int(w) + 1, int(h) + 1), pygame.SRCALPHA)
        pygame.draw.ellipse(s, (90, 88, 80, rng.randint(25, 55)), s.get_rect())
        surf.blit(s, (rng.uniform(r.x, max(r.x, r.right - w)),
                      rng.uniform(r.y, max(r.y, r.bottom - h))))
    m = int(k * 0.8)
    # stairwell box (raised, with its own shadow)
    if r.w > k * 5 and r.h > k * 5:
        bw, bh = int(k * rng.uniform(2.2, 3.0)), int(k * rng.uniform(1.8, 2.4))
        bx = rng.randint(r.x + m, r.right - m - bw)
        by = rng.randint(r.y + m, r.bottom - m - bh)
        o = max(2, int(k * 0.5))
        s = pygame.Surface((bw, bh), pygame.SRCALPHA)
        s.fill((0, 0, 0, 90))
        surf.blit(s, (bx + o, by + o))
        pygame.draw.rect(surf, _shade(base, 1.08), (bx, by, bw, bh))
        pygame.draw.rect(surf, _shade(base, 0.7), (bx, by, bw, bh), 1)
        pygame.draw.rect(surf, (90, 70, 56), (bx + bw // 4, by + bh - max(2, bh // 5),
                                              bw // 2, max(2, bh // 5)))
    # water tank
    if r.w > k * 8 and r.h > k * 8 and rng.random() < 0.7:
        tr = int(k * rng.uniform(1.0, 1.5))
        tx = rng.randint(r.x + m + tr, r.right - m - tr)
        ty = rng.randint(r.y + m + tr, r.bottom - m - tr)
        o = max(2, int(k * 0.6))
        s = pygame.Surface((tr * 2 + 2, tr * 2 + 2), pygame.SRCALPHA)
        pygame.draw.circle(s, (0, 0, 0, 90), (tr + 1, tr + 1), tr)
        surf.blit(s, (tx - tr + o - 1, ty - tr + o - 1))
        pygame.draw.circle(surf, (118, 96, 74), (tx, ty), tr)
        pygame.draw.circle(surf, (88, 70, 54), (tx, ty), tr, max(1, int(k * 0.2)))
        pygame.draw.circle(surf, (140, 116, 92), (tx - tr // 3, ty - tr // 3), max(1, tr // 3))
    _edges(surf, r, k, _shade(base, 1.15), _shade(base, 0.62))


ROOFS = (_roof_tiled, _roof_industrial, _roof_flat, _roof_concrete)


def draw_roofs(surf, buildings, k):
    for b in buildings:
        r = _px_rect(b, k)
        rng = random.Random(b.seed)
        sub = surf.subsurface(r)
        local = pygame.Rect(0, 0, r.w, r.h)
        ROOFS[b.style % len(ROOFS)](sub, local, k, rng)


def build_arena(side_px, k, world, seed):
    surf = pygame.Surface((side_px, side_px))
    rng = random.Random(f"combat-ground/{seed}")
    draw_ground(surf, rng, k, world.buildings)
    draw_curbs_and_shadows(surf, world.buildings, k)
    draw_roofs(surf, world.buildings, k)
    # arena wall
    t = max(3, int(k * 0.6))
    pygame.draw.rect(surf, (70, 66, 60), surf.get_rect(), t)
    pygame.draw.rect(surf, (110, 104, 94), surf.get_rect(), 1)
    return surf
