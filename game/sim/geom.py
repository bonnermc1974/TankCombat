"""Small 2D geometry helpers: oriented rectangles (tanks, wrecks), axis-aligned rectangles
(buildings), swept segments (shells). Pure Python, no pygame."""
import math


def obb_corners(cx, cy, ang, hl, hw):
    """Corners of a rectangle centered at (cx, cy), half-length hl along `ang`, half-width hw."""
    c, s = math.cos(ang), math.sin(ang)
    ax, ay = c * hl, s * hl          # forward half-vector
    bx, by = -s * hw, c * hw         # sideways half-vector
    return [
        (cx + ax + bx, cy + ay + by),
        (cx + ax - bx, cy + ay - by),
        (cx - ax - bx, cy - ay - by),
        (cx - ax + bx, cy - ay + by),
    ]


def rect_corners(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _axes(pts):
    out = []
    for i in range(2):  # rectangles: two edge directions are enough
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        out.append((y1 - y2, x2 - x1))
    return out


def _project(pts, nx, ny):
    lo = hi = pts[0][0] * nx + pts[0][1] * ny
    for x, y in pts[1:]:
        d = x * nx + y * ny
        if d < lo:
            lo = d
        elif d > hi:
            hi = d
    return lo, hi


def rects_overlap(a, b, eps=1e-9):
    """Separating-axis test for two rectangles given as 4 corners each.
    Touching edges do not count as overlapping (so tanks can slide along walls)."""
    for nx, ny in _axes(a) + _axes(b):
        alo, ahi = _project(a, nx, ny)
        blo, bhi = _project(b, nx, ny)
        if ahi <= blo + eps or bhi <= alo + eps:
            return False
    return True


def segment_aabb(x0, y0, x1, y1, rx, ry, rw, rh, pad=0.0):
    """First t in [0, 1] where segment p0->p1 enters the (padded) rectangle, or None.
    Returns 0 if p0 is already inside."""
    tmin, tmax = 0.0, 1.0
    for p, d, lo, hi in ((x0, x1 - x0, rx - pad, rx + rw + pad),
                         (y0, y1 - y0, ry - pad, ry + rh + pad)):
        if abs(d) < 1e-12:
            if p < lo or p > hi:
                return None
        else:
            t1 = (lo - p) / d
            t2 = (hi - p) / d
            if t1 > t2:
                t1, t2 = t2, t1
            if t1 > tmin:
                tmin = t1
            if t2 < tmax:
                tmax = t2
            if tmin > tmax:
                return None
    return tmin


def segment_obb(x0, y0, x1, y1, cx, cy, ang, hl, hw, pad=0.0):
    """Like segment_aabb, for an oriented rectangle."""
    c, s = math.cos(-ang), math.sin(-ang)

    def local(x, y):
        dx, dy = x - cx, y - cy
        return dx * c - dy * s, dx * s + dy * c

    lx0, ly0 = local(x0, y0)
    lx1, ly1 = local(x1, y1)
    return segment_aabb(lx0, ly0, lx1, ly1, -hl, -hw, 2 * hl, 2 * hw, pad)


def segment_leaves_square(x0, y0, x1, y1, size, pad=0.0):
    """First t in [0, 1] where the segment leaves the square [pad, size - pad]^2, or None."""
    lo, hi = pad, size - pad
    best = None
    for p, d in ((x0, x1 - x0), (y0, y1 - y0)):
        if abs(d) < 1e-12:
            continue
        end = p + d
        if end < lo:
            t = (lo - p) / d
        elif end > hi:
            t = (hi - p) / d
        else:
            continue
        t = max(0.0, t)
        if best is None or t < best:
            best = t
    return best


def moving_points_meet(a0, da, b0, db, radius):
    """Earliest t in [0, 1] where points a0 + t*da and b0 + t*db come within `radius`, or None.
    Checking the whole path means fast shells can't pass through each other between ticks."""
    px, py = a0[0] - b0[0], a0[1] - b0[1]
    vx, vy = da[0] - db[0], da[1] - db[1]
    c = px * px + py * py - radius * radius
    if c <= 0:
        return 0.0
    a = vx * vx + vy * vy
    if a < 1e-12:
        return None
    b = 2 * (px * vx + py * vy)
    disc = b * b - 4 * a * c
    if disc < 0:
        return None
    t = (-b - math.sqrt(disc)) / (2 * a)
    if 0.0 <= t <= 1.0:
        return t
    return None
