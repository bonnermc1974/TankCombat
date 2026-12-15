"""The game world and its fixed-tick update. No pygame here.

Coordinates are in blocks with y pointing down (screen-like). An angle of 0 faces +x (east);
positive angles rotate clockwise on screen. Input turn -1 ("A", left) therefore decreases the
angle.

A tank's turret angle is relative to its hull, so the turret turns with the hull; the gun
points along angle + turret (aim_angle). Tanks without a turret keep turret at 0.
"""
from dataclasses import dataclass, field
import math

import config
from game.content import vehicles
from game.sim import geom
from game.sim.inputs import NEUTRAL, InputFrame

TAU = math.tau


@dataclass
class Settings:
    reload_s: float = config.DEFAULT_RELOAD_S


@dataclass
class Building:
    x: float
    y: float
    w: float
    h: float
    style: int = 0          # roof style, cosmetic
    seed: int = 0           # roof detail seed, cosmetic

    def corners(self):
        return geom.rect_corners(self.x, self.y, self.w, self.h)


@dataclass
class Tank:
    id: int
    color: str
    is_ai: bool
    vtype: vehicles.VehicleType
    x: float
    y: float
    angle: float
    hp: float = 0.0
    turret: float = 0.0             # radians, relative to the hull
    alive: bool = True
    speed: float = 0.0
    reload_ticks: int = 0           # ticks until loaded
    shell_in_flight: bool = False
    last_fire_tick: int = -10_000
    track_l: float = 0.0            # distance each track has run (cosmetic: track animation)
    track_r: float = 0.0
    turning: int = 0                # last turn input actually applied (for sound/visuals)
    traversing: int = 0             # last turret input actually applied
    speed_mult: float = 1.0         # AI level scaling of drive speed (design doc §9.2)
    turn_mult: float = 1.0          # AI level scaling of turn rate
    reload_mult: float = 1.0        # AI level scaling of reload time (>1 = slower)
    ghost: bool = False             # disconnected player: frozen, can't be hit, not solid
    retired: bool = False           # left the match for good
    spawn_index: int = 0
    prev_x: float = 0.0
    prev_y: float = 0.0
    prev_angle: float = 0.0
    prev_turret: float = 0.0

    @property
    def aim_angle(self):
        """Where the gun points (world angle)."""
        return self.angle + self.turret

    @property
    def hl(self):
        return self.vtype.length / 2

    @property
    def hw(self):
        return self.vtype.width / 2

    def corners(self, x=None, y=None, angle=None):
        return geom.obb_corners(self.x if x is None else x, self.y if y is None else y,
                                self.angle if angle is None else angle, self.hl, self.hw)

    def pivot(self):
        p = self.vtype.pivot
        return self.x + math.cos(self.angle) * p, self.y + math.sin(self.angle) * p

    def barrel_tip(self):
        px, py = self.pivot()
        d = self.hl + self.vtype.barrel - self.vtype.pivot
        a = self.aim_angle
        return px + math.cos(a) * d, py + math.sin(a) * d


@dataclass
class Shell:
    id: int
    owner: int
    x: float
    y: float
    vx: float
    vy: float
    damage: float
    prev_x: float = 0.0
    prev_y: float = 0.0
    ox: float = 0.0                 # where it was fired from (for "longest hit")
    oy: float = 0.0


@dataclass
class Wreck:
    id: int
    tank_id: int
    color: str
    is_ai: bool
    x: float
    y: float
    angle: float
    hl: float
    hw: float
    created_tick: int
    vehicle: str = "mbt"
    turret: float = 0.0

    def corners(self):
        return geom.obb_corners(self.x, self.y, self.angle, self.hl, self.hw)


@dataclass
class World:
    size: float
    buildings: list
    spawns: list                    # list of (x, y, angle)
    settings: Settings = field(default_factory=Settings)
    tick: int = 0
    tanks: dict = field(default_factory=dict)
    shells: list = field(default_factory=list)
    wrecks: list = field(default_factory=list)
    _next_id: int = 1

    # --- setup -------------------------------------------------------------------
    def _new_id(self):
        i = self._next_id
        self._next_id += 1
        return i

    def add_tank(self, color, is_ai, spawn_index, vehicle_id="mbt"):
        vt = vehicles.get(vehicle_id)
        x, y, a = self.spawns[spawn_index]
        t = Tank(self._new_id(), color, is_ai, vt, x, y, a, hp=vt.hit_points,
                 spawn_index=spawn_index)
        t.prev_x, t.prev_y, t.prev_angle = x, y, a
        self.tanks[t.id] = t
        return t

    # --- queries -----------------------------------------------------------------
    def reload_total_ticks(self, tank):
        return max(1, round(self.settings.reload_s * tank.vtype.reload_mult * tank.reload_mult
                            * config.TICK_RATE))

    def is_loaded(self, tank):
        return tank.reload_ticks == 0 and not tank.shell_in_flight

    def _tank_blocked(self, tank, x, y, angle):
        corners = tank.corners(x, y, angle)
        lo, hi = 0.0, self.size
        for cx, cy in corners:
            if cx < lo or cx > hi or cy < lo or cy > hi:
                return True
        r = math.hypot(tank.hl, tank.hw)
        for b in self.buildings:
            if x + r <= b.x or x - r >= b.x + b.w or y + r <= b.y or y - r >= b.y + b.h:
                continue
            if geom.rects_overlap(corners, b.corners()):
                return True
        for w in self.wrecks:
            if math.hypot(w.x - x, w.y - y) >= r + math.hypot(w.hl, w.hw):
                continue
            if geom.rects_overlap(corners, w.corners()):
                return True
        for o in self.tanks.values():
            if o is tank or not o.alive or o.ghost or tank.ghost:
                continue
            if math.hypot(o.x - x, o.y - y) >= r + math.hypot(o.hl, o.hw):
                continue
            if geom.rects_overlap(corners, o.corners()):
                return True
        return False

    # --- update ------------------------------------------------------------------
    def step(self, inputs):
        """Advance one tick. `inputs` maps tank id -> InputFrame (missing = no input).
        Returns a list of event dicts for rendering and sound."""
        events = []
        for t in self.tanks.values():
            t.prev_x, t.prev_y, t.prev_angle = t.x, t.y, t.angle
            t.prev_turret = t.turret
        for s in self.shells:
            s.prev_x, s.prev_y = s.x, s.y

        for t in list(self.tanks.values()):
            if t.alive:
                self._drive(t, inputs.get(t.id, NEUTRAL))

        self._move_shells(events)

        for t in list(self.tanks.values()):
            if t.alive and self._trigger(t, inputs.get(t.id, NEUTRAL)):
                self._fire(t, events)

        self._age_wrecks(events)
        self.tick += 1
        return events

    def _trigger(self, t: Tank, inp: InputFrame):
        """Reload countdown and fire decision for one tank. True if it fires this tick."""
        if t.reload_ticks > 0:
            t.reload_ticks -= 1
        return bool(inp.fire and self.is_loaded(t))

    def predict_tank(self, t: Tank, inp: InputFrame):
        """Client-side prediction of one tank for one tick, using exactly the same rules as
        step() but without creating a shell. Returns True if the tank would fire."""
        t.prev_x, t.prev_y, t.prev_angle = t.x, t.y, t.angle
        t.prev_turret = t.turret
        if not t.alive:
            return False
        self._drive(t, inp)
        if self._trigger(t, inp):
            t.reload_ticks = self.reload_total_ticks(t)
            t.last_fire_tick = self.tick
            t.shell_in_flight = True
            return True
        return False

    def tank_overlaps(self, tank):
        """True if another solid tank overlaps this one (a ghost waits for this to clear)."""
        corners = tank.corners()
        for o in self.tanks.values():
            if o is tank or not o.alive or o.ghost:
                continue
            if geom.rects_overlap(corners, o.corners()):
                return True
        return False

    def set_vehicle(self, tank, vehicle_id):
        """Swap a tank's type (lobby choice): full hit points, turret straight."""
        tank.vtype = vehicles.get(vehicle_id)
        tank.hp = tank.vtype.hit_points
        tank.turret = tank.prev_turret = 0.0
        tank.reload_ticks, tank.shell_in_flight = 0, False

    def respawn(self, tank, spawn):
        x, y, a = spawn
        tank.x, tank.y, tank.angle = x, y, a
        tank.prev_x, tank.prev_y, tank.prev_angle = x, y, a
        tank.turret = tank.prev_turret = 0.0
        tank.alive, tank.hp, tank.speed = True, tank.vtype.hit_points, 0.0
        tank.reload_ticks, tank.shell_in_flight, tank.turning = 0, False, 0

    def line_clear(self, x0, y0, x1, y1):
        """True if nothing solid (buildings, wrecks) is on the segment."""
        for b in self.buildings:
            if geom.segment_aabb(x0, y0, x1, y1, b.x, b.y, b.w, b.h) is not None:
                return False
        for w in self.wrecks:
            if geom.segment_obb(x0, y0, x1, y1, w.x, w.y, w.angle, w.hl, w.hw) is not None:
                return False
        return True

    def _drive(self, t: Tank, inp: InputFrame):
        vt = t.vtype
        dt = config.TICK

        # rotate in place (cancelled if it would push into something)
        t.turning = 0
        rot = 0.0
        if inp.turn:
            rot = inp.turn * math.radians(vt.turn_rate * t.turn_mult) * dt
            new_a = (t.angle + rot) % TAU
            if not self._tank_blocked(t, t.x, t.y, new_a):
                t.angle = new_a
                t.turning = inp.turn
            else:
                rot = 0.0

        # turret (the gun barrel isn't solid, so nothing blocks it)
        t.traversing = 0
        if inp.traverse and vt.has_turret:
            step = inp.traverse * math.radians(vt.turret_rate * t.turn_mult) * dt
            t.turret = (t.turret + step + math.pi) % TAU - math.pi
            t.traversing = inp.traverse

        # accelerate toward the target speed
        top = vt.speed * t.speed_mult
        if inp.throttle > 0:
            target = top
        elif inp.throttle < 0:
            target = -top * vt.reverse_factor
        else:
            target = 0.0
        step = top / vt.accel_time * dt
        if t.speed < target:
            t.speed = min(target, t.speed + step)
        elif t.speed > target:
            t.speed = max(target, t.speed - step)

        # move, sliding along whatever is in the way
        dist = t.speed * dt
        moved = 0.0
        if dist:
            dx, dy = math.cos(t.angle) * dist, math.sin(t.angle) * dist
            for mx, my in ((dx, dy), (dx, 0.0), (0.0, dy)):
                if (mx or my) and not self._tank_blocked(t, t.x + mx, t.y + my, t.angle):
                    t.x += mx
                    t.y += my
                    moved = math.copysign(math.hypot(mx, my), dist)
                    break
            else:
                t.speed = 0.0

        # cosmetic track travel: turning in place runs the tracks in opposite directions
        t.track_l += moved + rot * t.hw
        t.track_r += moved - rot * t.hw

    def _fire(self, t: Tank, events):
        t.reload_ticks = self.reload_total_ticks(t)
        t.last_fire_tick = self.tick
        tip_x, tip_y = t.barrel_tip()
        a = t.aim_angle
        events.append({"type": "fire", "tank": t.id, "x": tip_x, "y": tip_y, "angle": a})
        vx = math.cos(a) * t.vtype.shell_speed
        vy = math.sin(a) * t.vtype.shell_speed
        shell = Shell(self._new_id(), t.id, tip_x, tip_y, vx, vy, t.vtype.shell_damage,
                      tip_x, tip_y, t.x, t.y)
        # Muzzle pressed against something: resolve the barrel segment immediately.
        px, py = t.pivot()
        hit = self._first_hit(shell, px, py, tip_x, tip_y)
        if hit is not None:
            self._resolve_hit(shell, hit, events)
            return
        t.shell_in_flight = True
        self.shells.append(shell)

    def _first_hit(self, shell, x0, y0, x1, y1):
        """Earliest collision of a shell moving x0,y0 -> x1,y1 against the static world and
        tanks. Returns (t, kind, obj) or None."""
        r = config.SHELL_RADIUS
        best = None

        def consider(t, kind, obj):
            nonlocal best
            if t is not None and (best is None or t < best[0]):
                best = (t, kind, obj)

        consider(geom.segment_leaves_square(x0, y0, x1, y1, self.size), "edge", None)
        for b in self.buildings:
            consider(geom.segment_aabb(x0, y0, x1, y1, b.x, b.y, b.w, b.h, r), "wall", b)
        for w in self.wrecks:
            consider(geom.segment_obb(x0, y0, x1, y1, w.x, w.y, w.angle, w.hl, w.hw, r),
                     "wreck", w)
        for o in self.tanks.values():
            if not o.alive or o.ghost or o.id == shell.owner:
                continue
            consider(geom.segment_obb(x0, y0, x1, y1, o.x, o.y, o.angle, o.hl, o.hw, r),
                     "tank", o)
        return best

    def _move_shells(self, events):
        dt = config.TICK
        paths = {}
        for s in self.shells:
            x1, y1 = s.x + s.vx * dt, s.y + s.vy * dt
            paths[s.id] = (x1, y1, self._first_hit(s, s.x, s.y, x1, y1))

        # shell vs shell: both cancel if they meet before either hits something else
        cancelled = {}
        r2 = 2 * config.SHELL_RADIUS
        for i, a in enumerate(self.shells):
            for b in self.shells[i + 1:]:
                if a.id in cancelled or b.id in cancelled:
                    continue
                t = geom.moving_points_meet((a.x, a.y), (a.vx * dt, a.vy * dt),
                                            (b.x, b.y), (b.vx * dt, b.vy * dt), r2)
                if t is None:
                    continue
                ha, hb = paths[a.id][2], paths[b.id][2]
                if (ha is None or t <= ha[0]) and (hb is None or t <= hb[0]):
                    cancelled[a.id] = (t, b)    # a emits the event for the pair
                    cancelled[b.id] = (t, None)

        remaining = []
        for s in self.shells:
            x1, y1, hit = paths[s.id]
            if s.id in cancelled:
                t, other = cancelled[s.id]
                s.x += (x1 - s.x) * t
                s.y += (y1 - s.y) * t
                self._end_shell(s)
                if other is not None:
                    events.append({"type": "shell_cancel", "x": s.x, "y": s.y,
                                   "shells": [s.id, other.id],
                                   "owners": [s.owner, other.owner]})
                continue
            if hit is None:
                s.x, s.y = x1, y1
                remaining.append(s)
                continue
            t = hit[0]
            s.x += (x1 - s.x) * t
            s.y += (y1 - s.y) * t
            self._resolve_hit(s, hit, events)
        self.shells = remaining

    def _end_shell(self, s: Shell):
        owner = self.tanks.get(s.owner)
        if owner is not None:
            owner.shell_in_flight = False

    def _resolve_hit(self, s: Shell, hit, events):
        _, kind, obj = hit
        self._end_shell(s)
        if kind == "tank":
            obj.hp = max(0.0, obj.hp - s.damage)
            events.append({"type": "hit_tank", "x": s.x, "y": s.y, "tank": obj.id,
                           "by": s.owner, "shell": s.id, "owner": s.owner,
                           "damage": s.damage, "hp": obj.hp, "kill": obj.hp <= 0,
                           "dist": math.hypot(obj.x - s.ox, obj.y - s.oy)})
            if obj.hp <= 0 and obj.alive:
                self._destroy_tank(obj, s.owner, events)
        else:
            events.append({"type": "hit_" + kind, "x": s.x, "y": s.y, "shell": s.id,
                           "owner": s.owner})

    def _destroy_tank(self, t: Tank, by, events):
        t.alive = False
        t.speed = 0.0
        t.prev_x, t.prev_y, t.prev_angle = t.x, t.y, t.angle
        self.wrecks.append(Wreck(self._new_id(), t.id, t.color, t.is_ai, t.x, t.y, t.angle,
                                 t.hl, t.hw, self.tick, t.vtype.id, t.turret))
        events.append({"type": "tank_destroyed", "tank": t.id, "by": by, "x": t.x, "y": t.y})

    def _age_wrecks(self, events):
        life = round(config.AI_WRECK_LIFETIME_S * config.TICK_RATE)
        keep = []
        for w in self.wrecks:
            if w.is_ai and self.tick - w.created_tick >= life:
                events.append({"type": "wreck_removed", "wreck": w.id})
                continue
            keep.append(w)
        self.wrecks = keep
