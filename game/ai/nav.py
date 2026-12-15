"""Navigation grid and A* pathfinding for the AI (design doc §9.1).

Cells are 2 x 2 blocks. A cell is free when a tank centered there could turn in place without
touching a building or the arena wall. Wrecks are added as obstacles when they appear.
"""
import heapq
import math

import config

CELL = 2.0
SQRT2 = math.sqrt(2)


class NavGrid:
    def __init__(self, world):
        self.size = world.size
        self.n = int(math.ceil(world.size / CELL))
        self.buildings_key = world.buildings
        c = config.NAV_CLEARANCE
        n = self.n
        self.static = bytearray(n * n)     # 1 = blocked
        for j in range(n):
            cy = (j + 0.5) * CELL
            for i in range(n):
                cx = (i + 0.5) * CELL
                if cx < c or cy < c or cx > world.size - c or cy > world.size - c:
                    self.static[j * n + i] = 1
        for b in world.buildings:
            self._block_rect(self.static, b.x, b.y, b.w, b.h, c)
        self.blocked = bytearray(self.static)
        self.wreck_key = ()

    def _block_rect(self, grid, x, y, w, h, c):
        n = self.n
        i0, i1 = max(0, int((x - c) / CELL)), min(n - 1, int((x + w + c) / CELL))
        j0, j1 = max(0, int((y - c) / CELL)), min(n - 1, int((y + h + c) / CELL))
        for j in range(j0, j1 + 1):
            cy = (j + 0.5) * CELL
            dy = max(y - cy, 0.0, cy - (y + h))
            for i in range(i0, i1 + 1):
                cx = (i + 0.5) * CELL
                dx = max(x - cx, 0.0, cx - (x + w))
                if dx * dx + dy * dy < c * c:
                    grid[j * n + i] = 1

    def update_wrecks(self, wrecks):
        key = tuple(w.id for w in wrecks)
        if key == self.wreck_key:
            return False
        self.wreck_key = key
        self.blocked = bytearray(self.static)
        n = self.n
        for w in wrecks:
            r = math.hypot(w.hl, w.hw) + config.NAV_CLEARANCE * 0.8
            i0, i1 = max(0, int((w.x - r) / CELL)), min(n - 1, int((w.x + r) / CELL))
            j0, j1 = max(0, int((w.y - r) / CELL)), min(n - 1, int((w.y + r) / CELL))
            for j in range(j0, j1 + 1):
                for i in range(i0, i1 + 1):
                    if math.hypot((i + 0.5) * CELL - w.x, (j + 0.5) * CELL - w.y) < r:
                        self.blocked[j * n + i] = 1
        return True

    # --- cells ---------------------------------------------------------------------------
    def cell_of(self, x, y):
        n = self.n
        return min(n - 1, max(0, int(x / CELL))), min(n - 1, max(0, int(y / CELL)))

    def center(self, i, j):
        return (i + 0.5) * CELL, (j + 0.5) * CELL

    def free(self, i, j):
        return 0 <= i < self.n and 0 <= j < self.n and not self.blocked[j * self.n + i]

    def nearest_free(self, i, j, max_r=12):
        if self.free(i, j):
            return i, j
        for r in range(1, max_r + 1):
            best = None
            for dj in range(-r, r + 1):
                for di in (-r, r) if abs(dj) != r else range(-r, r + 1):
                    if self.free(i + di, j + dj):
                        d = di * di + dj * dj
                        if best is None or d < best[0]:
                            best = (d, i + di, j + dj)
            if best:
                return best[1], best[2]
        return None

    def free_cells(self):
        n = self.n
        return [(i, j) for j in range(n) for i in range(n) if not self.blocked[j * n + i]]

    # --- A* ------------------------------------------------------------------------------
    def path(self, start, goal, max_nodes=6000):
        """World points from start to goal (both world coords), or None."""
        s = self.nearest_free(*self.cell_of(*start))
        g = self.nearest_free(*self.cell_of(*goal))
        if s is None or g is None:
            return None
        if s == g:
            return [goal]
        n = self.n
        blocked = self.blocked
        gi, gj = g

        def h(i, j):
            dx, dy = abs(i - gi), abs(j - gj)
            return (dx + dy) + (SQRT2 - 2) * min(dx, dy)

        open_ = [(h(*s), 0.0, s)]
        came = {s: None}
        cost = {s: 0.0}
        expanded = 0
        while open_:
            _, gc, cur = heapq.heappop(open_)
            if cur == g:
                break
            if gc > cost.get(cur, 1e18):
                continue
            expanded += 1
            if expanded > max_nodes:
                return None
            ci, cj = cur
            for di, dj, step in ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
                                 (1, 1, SQRT2), (1, -1, SQRT2), (-1, 1, SQRT2),
                                 (-1, -1, SQRT2)):
                ni, nj = ci + di, cj + dj
                if not (0 <= ni < n and 0 <= nj < n) or blocked[nj * n + ni]:
                    continue
                if di and dj and (blocked[cj * n + ni] or blocked[nj * n + ci]):
                    continue        # don't cut corners
                nc = gc + step
                if nc < cost.get((ni, nj), 1e18):
                    cost[(ni, nj)] = nc
                    came[(ni, nj)] = cur
                    heapq.heappush(open_, (nc + h(ni, nj), nc, (ni, nj)))
        if g not in came:
            return None
        cells = []
        cur = g
        while cur is not None:
            cells.append(cur)
            cur = came[cur]
        cells.reverse()
        pts = [self.center(i, j) for i, j in cells[1:]]
        return pts or [goal]
