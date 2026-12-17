"""Draws a straight-overhead modern main battle tank with polygons (design doc §6.1).

Local coordinates are in blocks: +x is forward (the gun), +y is the tank's right side.
The hull is 5.6 x 2.8 blocks, centered on (0, 0). The turret turns around (PIVOT, 0), the same
point the simulation uses (VehicleType.pivot). art="td" draws a turretless tank destroyer:
a low casemate with a long fixed gun.
"""
import math

import pygame
import pygame.gfxdraw

# (base, dark, light) per color
PALETTES = {
    "red":   ((150, 58, 46), (92, 34, 28), (190, 96, 78)),
    "blue":  ((58, 88, 140), (32, 50, 86), (100, 132, 182)),
    "green": ((86, 112, 58), (50, 68, 34), (128, 154, 92)),
    "white": ((196, 200, 196), (128, 134, 134), (232, 236, 232)),
    "ai":    ((64, 66, 68), (34, 35, 37), (104, 107, 110)),
    "wreck": ((48, 44, 40), (24, 22, 20), (74, 64, 56)),
}
TRACK = (34, 33, 31)
TRACK_LINE = (70, 68, 62)
METAL_DARK = (28, 28, 28)

HULL = [(-2.75, -1.0), (2.15, -1.0), (2.75, -0.62), (2.75, 0.62), (2.15, 1.0), (-2.75, 1.0)]
GLACIS = [(2.15, -1.0), (2.75, -0.62), (2.75, 0.62), (2.15, 1.0), (1.85, 0.8), (1.85, -0.8)]
ENGINE_DECK = [(-2.65, -0.78), (-2.1, -0.78), (-2.1, 0.78), (-2.65, 0.78)]
TURRET = [(-1.45, -0.98), (0.45, -0.98), (1.3, -0.42), (1.3, 0.42), (0.45, 0.98), (-1.45, 0.98)]
TURRET_TOP = [(-1.3, -0.8), (0.38, -0.8), (1.1, -0.34), (1.1, 0.34), (0.38, 0.8), (-1.3, 0.8)]
TURRET_BEVEL = [(-1.3, -0.8), (0.38, -0.8), (1.1, -0.34), (0.85, -0.3), (0.28, -0.64),
                (-1.15, -0.64)]
BUSTLE = [(-2.0, -0.9), (-1.45, -0.9), (-1.45, 0.9), (-2.0, 0.9)]
MANTLET = [(1.1, -0.28), (1.55, -0.28), (1.55, 0.28), (1.1, 0.28)]
TRACK_L = (-2.8, -1.4, 5.55, 0.46)   # x, y, w, h
TRACK_R = (-2.8, 0.94, 5.55, 0.46)
TRACK_PITCH = 0.42
GUN_START, GUN_END = 1.55, 4.7
PIVOT = -0.2

# tank destroyer: casemate fighting compartment, gun fixed in the front plate
CASEMATE = [(-1.9, -0.96), (1.2, -0.96), (2.2, -0.5), (2.2, 0.5), (1.2, 0.96), (-1.9, 0.96)]
CASEMATE_TOP = [(-1.75, -0.78), (1.1, -0.78), (1.95, -0.4), (1.95, 0.4), (1.1, 0.78),
                (-1.75, 0.78)]
CASEMATE_BEVEL = [(1.1, -0.78), (1.95, -0.4), (1.95, 0.4), (1.1, 0.78), (1.0, 0.6),
                  (1.0, -0.6)]
TD_GUN_START, TD_GUN_END = 1.9, 5.6


def _mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _rect_poly(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


class _Xf:
    """Local tank coordinates -> screen pixels. (ox, 0) in local coordinates lands on (sx, sy):
    the hull uses ox = 0, the turret its pivot."""

    def __init__(self, sx, sy, ang, scale, ox=0.0):
        self.sx, self.sy, self.k, self.ox = sx, sy, scale, ox
        self.c, self.s = math.cos(ang), math.sin(ang)

    def pt(self, x, y):
        x -= self.ox
        return (self.sx + (x * self.c - y * self.s) * self.k,
                self.sy + (x * self.s + y * self.c) * self.k)

    def poly(self, pts):
        return [self.pt(x, y) for x, y in pts]


def _fill(surf, pts, color, aa_edge=True):
    ipts = [(round(x), round(y)) for x, y in pts]
    pygame.gfxdraw.filled_polygon(surf, ipts, color)
    if aa_edge:
        pygame.gfxdraw.aapolygon(surf, ipts, color)


def _circle(surf, xf, x, y, r, color, outline=None):
    cx, cy = xf.pt(x, y)
    rad = max(1, round(r * xf.k))
    pygame.gfxdraw.filled_circle(surf, round(cx), round(cy), rad, color)
    pygame.gfxdraw.aacircle(surf, round(cx), round(cy), rad, outline or color)


def _line(surf, xf, a, b, color, width=1):
    pygame.draw.line(surf, color, xf.pt(*a), xf.pt(*b), width)


def _track(surf, xf, rect, travel, color, line):
    x, y, w, h = rect
    _fill(surf, xf.poly(_rect_poly(x, y, w, h)), color)
    if xf.k < 3:
        return
    off = travel % TRACK_PITCH
    lx = x + off
    while lx < x + w:
        _line(surf, xf, (lx, y + 0.04), (lx, y + h - 0.04), line, 1)
        lx += TRACK_PITCH


def draw_tank(surf, sx, sy, ang, scale, color, track_l=0.0, track_r=0.0, recoil=0.0,
              wreck=False, turret=0.0, art="tank"):
    """Draw a tank centered at screen (sx, sy), hull facing `ang` radians, turret turned
    `turret` radians from the hull, `scale` px per block."""
    base, dark, light = PALETTES["wreck" if wreck else color]
    xf = _Xf(sx, sy, ang, scale)
    track_col = (26, 24, 22) if wreck else TRACK
    track_line = (44, 40, 36) if wreck else TRACK_LINE

    # tracks
    _track(surf, xf, TRACK_L, track_l, track_col, track_line)
    _track(surf, xf, TRACK_R, track_r, track_col, track_line)

    # hull
    _fill(surf, xf.poly(HULL), dark)
    inner = [(x * 0.97, y * 0.9) for x, y in HULL]
    hull_col = _mix(base, dark, 0.4)
    _fill(surf, xf.poly(inner), hull_col)
    _fill(surf, xf.poly(GLACIS), light)
    _fill(surf, xf.poly(ENGINE_DECK), dark)
    if scale >= 4:
        for i in range(5):
            gy = -0.66 + i * 0.33
            _line(surf, xf, (-2.6, gy), (-2.15, gy), hull_col, 1)
    # headlight / tool details on the front fenders
    _circle(surf, xf, 2.45, -0.85, 0.09, METAL_DARK)
    _circle(surf, xf, 2.45, 0.85, 0.09, METAL_DARK)

    if art == "td":
        _casemate(surf, xf, base, dark, light, recoil, scale)
    else:
        px, py = xf.pt(PIVOT, 0.0)
        _turret(surf, _Xf(px, py, ang + turret, scale, PIVOT), base, dark, light, recoil, scale)

    if wreck:
        # scorch marks
        _circle(surf, xf, -0.3, 0.1, 0.55, (30, 26, 22))
        _circle(surf, xf, 0.8, -0.4, 0.3, (36, 30, 26))


def tank_icon(size, color="red"):
    """A tank on a transparent square, pointing up and right with the turret turned a little:
    the window icon and the exe icon. Drawn 4x larger and scaled down for smooth edges."""
    big = size * 4
    surf = pygame.Surface((big, big), pygame.SRCALPHA)
    scale = big / 6.0
    ang = -math.pi / 4
    # the gun reaches further forward than the hull does back: shift the center back a bit
    c, s = math.cos(ang), math.sin(ang)
    sx, sy = big / 2 - c * 0.9 * scale, big / 2 - s * 0.9 * scale
    draw_tank(surf, sx, sy, ang, scale, color, turret=-0.25)
    return pygame.transform.smoothscale(surf, (size, size))


def _casemate(surf, xf, base, dark, light, recoil, scale):
    _fill(surf, xf.poly([(x - 0.15, y + 0.15) for x, y in CASEMATE]),
          _mix(dark, (0, 0, 0), 0.35), aa_edge=False)
    _fill(surf, xf.poly(CASEMATE), dark)
    _fill(surf, xf.poly(CASEMATE_TOP), base)
    _fill(surf, xf.poly(CASEMATE_BEVEL), light)
    pygame.gfxdraw.aapolygon(surf, [(round(x), round(y)) for x, y in xf.poly(CASEMATE)],
                             _mix(dark, METAL_DARK, 0.6))
    if scale >= 4:                          # armor plate seams
        _line(surf, xf, (-0.4, -0.78), (-0.4, 0.78), dark, 1)
        _line(surf, xf, (-1.75, 0.0), (-0.4, 0.0), dark, 1)
    # long heavy gun with a muzzle brake, through a ball mantlet in the front plate
    r = recoil
    _circle(surf, xf, 1.85, 0.0, 0.36, dark)
    _circle(surf, xf, 1.85, 0.0, 0.26, base, dark)
    _fill(surf, xf.poly(_rect_poly(TD_GUN_START - r, -0.14, TD_GUN_END - TD_GUN_START, 0.28)),
          dark)
    _fill(surf, xf.poly(_rect_poly(TD_GUN_START - r, -0.08, TD_GUN_END - TD_GUN_START, 0.09)),
          base)
    _fill(surf, xf.poly(_rect_poly(TD_GUN_END - 0.42 - r, -0.24, 0.42, 0.48)), METAL_DARK)
    # hatches and periscopes
    _circle(surf, xf, -1.0, 0.42, 0.26, dark)
    _circle(surf, xf, -1.0, 0.42, 0.17, base, dark)
    _circle(surf, xf, -1.0, -0.42, 0.2, dark)
    _fill(surf, xf.poly(_rect_poly(0.55, -0.62, 0.3, 0.2)), METAL_DARK)
    _fill(surf, xf.poly(_rect_poly(0.55, 0.42, 0.3, 0.2)), METAL_DARK)


def _turret(surf, xf, base, dark, light, recoil, scale):
    """The turret, bustle and gun, drawn in a frame that turns around the pivot."""
    # turret, with a soft shadow on the hull behind/right of it
    _fill(surf, xf.poly([(x - 0.15, y + 0.15) for x, y in TURRET]),
          _mix(dark, (0, 0, 0), 0.35), aa_edge=False)
    _fill(surf, xf.poly(BUSTLE), dark)
    if scale >= 4:
        for i in range(4):
            by = -0.75 + i * 0.5
            _line(surf, xf, (-1.98, by), (-1.47, by), base, 1)
    _fill(surf, xf.poly(TURRET), dark)
    _fill(surf, xf.poly(TURRET_TOP), base)
    pygame.gfxdraw.aapolygon(surf, [(round(x), round(y)) for x, y in xf.poly(TURRET)],
                             _mix(dark, METAL_DARK, 0.6))
    # light upper-left bevel on the turret top
    _fill(surf, xf.poly(TURRET_BEVEL), light)

    # gun (recoils back into the turret when firing)
    r = recoil
    _fill(surf, xf.poly(MANTLET), dark)
    _fill(surf, xf.poly(_rect_poly(GUN_START - r, -0.11, GUN_END - GUN_START, 0.22)), dark)
    _fill(surf, xf.poly(_rect_poly(GUN_START - r, -0.07, GUN_END - GUN_START, 0.08)), base)
    _fill(surf, xf.poly(_rect_poly(3.0 - r, -0.17, 0.5, 0.34)), dark)          # fume extractor
    _fill(surf, xf.poly(_rect_poly(GUN_END - 0.14 - r, -0.14, 0.14, 0.28)), METAL_DARK)

    # hatches and sights
    _circle(surf, xf, -0.6, 0.42, 0.26, dark)
    _circle(surf, xf, -0.6, 0.42, 0.17, base, dark)
    _circle(surf, xf, -0.6, -0.42, 0.2, dark)
    _fill(surf, xf.poly(_rect_poly(0.3, -0.7, 0.34, 0.22)), METAL_DARK)        # gunner's sight
    _fill(surf, xf.poly(_rect_poly(-0.15, 0.5, 0.26, 0.26)), dark)             # commander's sight


def draw_tank_alpha(surf, sx, sy, ang, scale, color, alpha, **kw):
    """Same as draw_tank, but semi-transparent (fading wrecks, later ghosts)."""
    size = int(scale * 12) + 4
    tmp = pygame.Surface((size, size), pygame.SRCALPHA)
    draw_tank(tmp, size / 2, size / 2, ang, scale, color, **kw)
    tmp.set_alpha(max(0, min(255, int(alpha))))
    surf.blit(tmp, (sx - size / 2, sy - size / 2))
