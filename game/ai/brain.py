"""The AI tank controller (design doc §9). Reads the world, returns an InputFrame each tick,
exactly like a player's keyboard. It can't see through walls: it remembers where it last saw
you (and, with AI communication on, what its teammates saw).

States: patrol (wander / look for you), seek (go to where you were seen), engage (you're in
sight: aim and fire, keep range), cover (hide while reloading). Dodging overrides the throttle
when a shell is about to hit.

A turreted tank aims with the turret while the hull keeps moving: it closes in or backs off to
its fighting range, and from level 6 circles sideways so it's harder to hit. Out of a fight
it points the turret at where it expects you. A tank without a turret (tank destroyer) aims
by turning the hull, so it stops to shoot.
"""
import math
import random

import config
from game.ai import levels
from game.ai.aim import Aimer, aim_step, turn_step
from game.ai.nav import NavGrid
from game.sim import geom
from game.sim.inputs import InputFrame


def _wrap(a):
    return (a + math.pi) % math.tau - math.pi


class _Probe:
    """Stand-in shell for tracing a would-be shot."""

    def __init__(self, owner):
        self.owner = owner


class AITeam:
    """Shared by all AI tanks on the host: the navigation grid, and (with communication on)
    a blackboard of sightings and roles (design doc §9.3)."""

    def __init__(self, comms=False):
        self.comms = comms
        self.nav = None
        self.sightings = {}         # human tank id -> (x, y, tick)
        self.members = []

    def nav_for(self, world):
        if self.nav is None or self.nav.buildings_key is not world.buildings:
            self.nav = NavGrid(world)
            self.sightings.clear()
        self.nav.update_wrecks(world.wrecks)
        return self.nav

    def report(self, target, tick):
        self.sightings[target.id] = (target.x, target.y, tick)

    def role(self, brain, target_id, world):
        """'engage' for the AI tank closest to the target, 'flank' (with a side) for others."""
        seen = self.sightings.get(target_id)
        if not self.comms or seen is None:
            return "engage", 1
        hunters = []
        for b in self.members:
            t = world.tanks.get(b.tank_id)
            if t is not None and t.alive:
                hunters.append((math.hypot(t.x - seen[0], t.y - seen[1]), b.tank_id))
        hunters.sort()
        ids = [i for _, i in hunters]
        if not ids or ids[0] == brain.tank_id:
            return "engage", 1
        k = ids.index(brain.tank_id) if brain.tank_id in ids else 1
        return "flank", (1 if k % 2 else -1)


class Brain:
    def __init__(self, tank_id, level, team: AITeam, seed=None, targets_fn=None):
        self.tank_id = tank_id
        self.team = team
        team.members.append(self)
        self.rng = random.Random(seed)
        self.p = levels.params(level)
        self.aimer = Aimer(self.p.level, random.Random(self.rng.random()))
        self.targets_fn = targets_fn or (lambda world: [t for t in world.tanks.values()
                                                       if not t.is_ai and not t.ghost])
        self.state = "patrol"
        self.target_id = None
        self.memory = None          # (x, y, tick) of the last time this tank saw its target
        self.goal = None
        self.path = []
        self.next_think = 0
        self.repath_at = 0
        self.stuck_ticks = 0
        self.unstick = 0
        self.unstick_turn = 1
        self.unstick_dir = 1
        self.blocked_ticks = 0
        self.last_pos = None
        self.dodge = None           # (shell id, throttle, until tick)
        self.judged = set()         # shell ids already judged for dodging
        self.map_key = None
        self.strafe_side = self.rng.choice((-1, 1))
        self.strafe_until = 0

    # --- level -------------------------------------------------------------------------
    @property
    def level(self):
        return self.p.level

    def set_level(self, level):
        self.p = levels.params(level)
        self.aimer.level = self.p.level
        self.aimer.intent = None

    def apply_level_to_tank(self, tank):
        """Level scales drive speed, turn rate and reload speed (design doc §9.2)."""
        tank.speed_mult = tank.turn_mult = self.p.mult
        tank.reload_mult = 1.0 / self.p.mult

    # --- perception -----------------------------------------------------------------------
    def _visible(self, world, me, t):
        return world.line_clear(me.x, me.y, t.x, t.y)

    def _think(self, world, me):
        p = self.p
        targets = [t for t in self.targets_fn(world) if t.alive and t.id != me.id]
        visible = [t for t in targets if self._visible(world, me, t)]
        if visible:
            tgt = min(visible, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
            self.target_id = tgt.id
            self.memory = (tgt.x, tgt.y, world.tick)
            self.team.report(tgt, world.tick)
            loaded = world.is_loaded(me)
            dist = math.hypot(tgt.x - me.x, tgt.y - me.y)
            if p.cover and not loaded and dist < 60 and self.state != "cover":
                self._go_to_cover(world, me, tgt)
            elif p.cover and self.state == "cover" and not loaded:
                pass                        # stay hidden until loaded
            else:
                self.state = "engage"
            return
        if self.state == "cover" and not world.is_loaded(me):
            return
        # not in sight: use memory, or the team's sightings when communicating
        known = self.memory
        if self.team.comms:
            for t in targets:
                s = self.team.sightings.get(t.id)
                if s and (known is None or s[2] > known[2]):
                    known, self.target_id = s, t.id
        if known and p.seeks and world.tick - known[2] < 60 * config.TICK_RATE:
            goal = (known[0], known[1])
            role, side = self.team.role(self, self.target_id, world)
            if role == "flank" or (p.flank and self.rng.random() < 0.5):
                goal = self._flank_point(world, me, goal, side)
            if self.state != "seek" or self.goal is None or \
                    math.hypot(goal[0] - self.goal[0], goal[1] - self.goal[1]) > 8:
                self._set_goal(world, me, goal)
            self.state = "seek"
            if math.hypot(me.x - known[0], me.y - known[1]) < 6:
                self.memory = None          # got there, nothing here: forget
                if self.team.comms and self.target_id in self.team.sightings:
                    del self.team.sightings[self.target_id]
            return
        if self.state != "patrol" or not self.path or self.rng.random() < p.wander:
            self.state = "patrol"
            self._set_goal(world, me, self._patrol_point(world, me, targets))

    def _patrol_point(self, world, me, targets):
        nav = self.team.nav_for(world)
        cells = nav.free_cells()
        for _ in range(20):
            i, j = self.rng.choice(cells)
            x, y = nav.center(i, j)
            if self.p.hunts and targets and self.rng.random() < 0.5:
                # hunters drift toward the middle of the map, where players have to pass
                m = world.size / 2
                x, y = (x + m) / 2, (y + m) / 2
            if math.hypot(x - me.x, y - me.y) > 20:
                return x, y
        return nav.center(*self.rng.choice(cells))

    def _flank_point(self, world, me, at, side):
        dx, dy = me.x - at[0], me.y - at[1]
        d = math.hypot(dx, dy) or 1.0
        a = math.atan2(dy, dx) + side * math.radians(70)
        r = min(30.0, d)
        x = min(max(at[0] + math.cos(a) * r, 6), world.size - 6)
        y = min(max(at[1] + math.sin(a) * r, 6), world.size - 6)
        return x, y

    def _go_to_cover(self, world, me, tgt):
        nav = self.team.nav_for(world)
        ci, cj = nav.cell_of(me.x, me.y)
        best = None
        for dj in range(-12, 13, 2):
            for di in range(-12, 13, 2):
                i, j = ci + di, cj + dj
                if not nav.free(i, j):
                    continue
                x, y = nav.center(i, j)
                d = math.hypot(x - me.x, y - me.y)
                if best is not None and d >= best[0]:
                    continue
                if not world.line_clear(tgt.x, tgt.y, x, y):
                    best = (d, x, y)
        if best is None:
            self.state = "engage"
            return
        self.state = "cover"
        self._set_goal(world, me, (best[1], best[2]))

    # --- movement --------------------------------------------------------------------------
    def _set_goal(self, world, me, goal):
        self.goal = goal
        nav = self.team.nav_for(world)
        self.path = nav.path((me.x, me.y), goal) or []
        self.repath_at = world.tick + 2 * config.TICK_RATE

    def _waypoint(self, world, me):
        # skip waypoints we can already drive straight to (string pulling)
        while len(self.path) > 1 and math.hypot(self.path[0][0] - me.x,
                                                self.path[0][1] - me.y) < 3.0:
            self.path.pop(0)
        if world.tick % 6 == 0:
            hw = me.hw + 0.6
            for k in range(min(len(self.path) - 1, 8), 0, -1):
                wx, wy = self.path[k]
                a = math.atan2(wy - me.y, wx - me.x)
                ox, oy = -math.sin(a) * hw, math.cos(a) * hw
                if all(world.line_clear(me.x + s * ox, me.y + s * oy, wx + s * ox, wy + s * oy)
                       for s in (-1, 0, 1)):
                    del self.path[:k]
                    break
        return self.path[0] if self.path else None

    def _steer(self, world, me, point, arrive=2.5):
        """(throttle, turn) to drive to a point."""
        dx, dy = point[0] - me.x, point[1] - me.y
        dist = math.hypot(dx, dy)
        if dist < arrive:
            return 0, 0
        diff = _wrap(math.atan2(dy, dx) - me.angle)
        half = turn_step(me) * 0.55
        if self.p.reverses and abs(diff) > math.radians(135) and dist < 14:
            back = _wrap(diff + math.pi)        # back up to it
            return -1, (0 if abs(back) < half else (1 if back > 0 else -1))
        turn = 0 if abs(diff) < half else (1 if diff > 0 else -1)
        throttle = 1 if abs(diff) < math.radians(55) else 0
        return throttle, turn

    def _follow_path(self, world, me):
        if not self.path:
            return 0, 0
        wp = self._waypoint(world, me)
        if wp is None:
            return 0, 0
        last = len(self.path) == 1
        throttle, turn = self._steer(world, me, wp)
        if last and throttle == 0 and turn == 0:
            self.path = []
        return throttle, turn

    # --- dodging -----------------------------------------------------------------------------
    def _dodge(self, world, me):
        if self.dodge and world.tick < self.dodge[2]:
            if any(s.id == self.dodge[0] for s in world.shells):
                return self.dodge[1]
        self.dodge = None
        for s in world.shells:
            if s.owner == me.id or s.id in self.judged:
                continue
            sp2 = s.vx * s.vx + s.vy * s.vy
            if sp2 <= 0:
                continue
            rx, ry = me.x - s.x, me.y - s.y
            t = (rx * s.vx + ry * s.vy) / sp2           # seconds to closest approach
            if not 0 < t < 1.0:
                continue
            cx, cy = s.x + s.vx * t, s.y + s.vy * t
            miss = math.hypot(me.x - cx, me.y - cy)
            if miss > me.hw + 2.0:
                continue
            self.judged.add(s.id)
            if self.rng.random() >= self.p.dodge:
                continue
            # move along our heading, whichever way takes us away from the shell's line
            ax, ay = me.x - cx, me.y - cy
            dot = math.cos(me.angle) * ax + math.sin(me.angle) * ay
            throttle = 1 if dot >= 0 else -1
            self.dodge = (s.id, throttle, world.tick + int(t * config.TICK_RATE) + 6)
            return throttle
        if len(self.judged) > 200:
            self.judged = set(sorted(self.judged)[-50:])
        return None

    # --- firing safety -------------------------------------------------------------------------
    def _friend_in_line(self, world, me, tgt):
        if self.rng.random() >= self.p.ff_check:
            return False
        for o in world.tanks.values():
            if o.id in (me.id, tgt.id) or not o.alive or not o.is_ai:
                continue
            t = geom.segment_obb(me.x, me.y, tgt.x, tgt.y, o.x, o.y, o.angle, o.hl, o.hw, 1.0)
            if t is not None:
                return True
        return False

    def _shot_path_clear(self, world, me, tgt):
        """Trace a shell fired now along the barrel: does it get as far as the target
        without hitting a wall, wreck or other tank first?"""
        dist = math.hypot(tgt.x - me.x, tgt.y - me.y)
        tip_x, tip_y = me.barrel_tip()
        a = me.aim_angle
        ex = me.x + math.cos(a) * (dist + 4)
        ey = me.y + math.sin(a) * (dist + 4)
        probe = _Probe(me.id)
        hit = world._first_hit(probe, tip_x, tip_y, ex, ey)
        if hit is None:
            return True
        t, kind, obj = hit
        if kind == "tank" and obj.id == tgt.id:
            return True
        reach = t * math.hypot(ex - tip_x, ey - tip_y)
        return reach > dist - (me.hl + me.vtype.barrel) - tgt.hl

    def _unstuck(self, world, me, throttle, turn):
        """If the tank is told to move or turn but nothing changes (wedged against a wall or
        another tank), back up (or drive forward on alternate tries) with a turn."""
        if self.unstick > 0:
            self.unstick -= 1
            if self.unstick == 0 and self.goal and self.state != "engage":
                self._set_goal(world, me, self.goal)
            return self.unstick_dir, self.unstick_turn
        pos = (me.x, me.y, me.angle)
        if self.last_pos and (throttle or turn) and \
                math.hypot(pos[0] - self.last_pos[0], pos[1] - self.last_pos[1]) < 0.02 and \
                abs(_wrap(pos[2] - self.last_pos[2])) < 1e-4:
            self.stuck_ticks += 1
        else:
            self.stuck_ticks = 0
        self.last_pos = pos
        if self.stuck_ticks > 20:
            self.stuck_ticks = 0
            self.unstick = 25
            self.unstick_dir = -1 if self.unstick_dir > 0 else 1
            self.unstick_turn = self.rng.choice((-1, 1))
            return self.unstick_dir, self.unstick_turn
        return None

    # --- turreted tanks: the hull while fighting, the turret while not --------------------------
    def _lane_clear(self, world, me, x, y):
        """Can the hull drive straight from here to (x, y)?"""
        m = me.hl + 1.0
        if not (m < x < world.size - m and m < y < world.size - m):
            return False
        a = math.atan2(y - me.y, x - me.x)
        hw = me.hw + 0.6
        ox, oy = -math.sin(a) * hw, math.cos(a) * hw
        return all(world.line_clear(me.x + s * ox, me.y + s * oy, x + s * ox, y + s * oy)
                   for s in (-1, 0, 1))

    def _engage_move(self, world, me, tgt, dist):
        """(throttle, turn) for the hull of a turreted tank in a fight."""
        p = self.p
        if not p.keep_range:
            return 0, 0                         # low levels stop to shoot
        lo, hi = p.keep_range
        toward = math.atan2(tgt.y - me.y, tgt.x - me.x)
        push = self.team.comms and p.level >= 5 and tgt.reload_ticks > 0 and dist > 14
        if dist > hi or push:
            return self._steer(world, me, (tgt.x, tgt.y))
        if dist < lo:
            back = (me.x - math.cos(toward) * 10, me.y - math.sin(toward) * 10)
            if self._lane_clear(world, me, *back):
                return self._steer(world, me, back, arrive=1.0)
        if not p.strafes:
            return 0, 0
        # circle sideways around the target; switch sides now and then, or when blocked
        if world.tick >= self.strafe_until:
            self.strafe_side = self.rng.choice((-1, 1))
            self.strafe_until = world.tick + self.rng.randint(2, 4) * config.TICK_RATE
        for side in (self.strafe_side, -self.strafe_side):
            a = toward + side * math.radians(90)
            pt = (me.x + math.cos(a) * 9, me.y + math.sin(a) * 9)
            if self._lane_clear(world, me, *pt):
                self.strafe_side = side
                return self._steer(world, me, pt, arrive=1.0)
        return 0, 0

    def _idle_turret(self, world, me):
        """Out of a fight: point the turret where the target is expected, else forward."""
        look = None
        if self.memory is not None:
            look = self.memory
        elif self.team.comms and self.target_id in self.team.sightings:
            look = self.team.sightings[self.target_id]
        if look is not None:
            px, py = me.pivot()
            want = _wrap(math.atan2(look[1] - py, look[0] - px) - me.angle)
        else:
            want = 0.0
        diff = _wrap(want - me.turret)
        return 0 if abs(diff) < aim_step(me) * 0.55 else (1 if diff > 0 else -1)

    # --- main ----------------------------------------------------------------------------------
    def get_input(self, world, mode="hunt"):
        me = world.tanks.get(self.tank_id)
        if me is None or not me.alive or mode == "idle":
            return InputFrame(world.tick)
        if mode == "aim":                   # practice target: turns and shoots, never drives
            tgt = next((t for t in self.targets_fn(world) if t.alive and t.id != me.id), None)
            if tgt is None:
                return InputFrame(world.tick)
            cmd, fire = self.aimer.update(world, me, tgt, self._visible(world, me, tgt))
            if me.vtype.has_turret:
                return InputFrame(world.tick, 0, 0, fire, cmd)
            return InputFrame(world.tick, 0, cmd, fire)
        jumped = self.last_pos is not None and \
            math.hypot(me.x - self.last_pos[0], me.y - self.last_pos[1]) > 10
        if self.map_key is not world.buildings or jumped:  # new map, or respawned
            self.map_key = world.buildings
            self.last_pos = None
            self.memory, self.path, self.goal, self.state = None, [], None, "patrol"
            self.next_think = 0
        self.team.nav_for(world)
        if world.tick >= self.next_think:
            self.next_think = world.tick + max(1, round(self.p.reaction_s * config.TICK_RATE))
            self._think(world, me)
        elif self.state in ("seek", "patrol", "cover") and world.tick >= self.repath_at \
                and self.goal:
            self._set_goal(world, me, self.goal)

        throttle, turn, fire, traverse = 0, 0, False, 0
        turret = me.vtype.has_turret
        tgt = world.tanks.get(self.target_id) if self.target_id is not None else None
        if self.state == "engage" and tgt is not None and tgt.alive and turret:
            visible = self._visible(world, me, tgt)
            dist = math.hypot(tgt.x - me.x, tgt.y - me.y)
            throttle, turn = self._engage_move(world, me, tgt, dist)
            override = self._dodge(world, me), self._unstuck(world, me, throttle, turn)
            if override[0] is not None:
                throttle = override[0]
            if override[1] is not None:
                throttle, turn = override[1]
            path_ok = visible and (self.aimer.intent == "miss" or
                                   self._shot_path_clear(world, me, tgt))
            can_fire = path_ok and not self._friend_in_line(world, me, tgt)
            hull_rot = turn * turn_step(me)
            traverse, fire = self.aimer.update(world, me, tgt, can_fire, hull_rot)
            if visible and world.is_loaded(me) and not fire:
                self.blocked_ticks += 1
            else:
                self.blocked_ticks = 0
            if self.blocked_ticks > 90:     # can't get a shot off: move to get a clean line
                self.blocked_ticks = 0
                self.memory = (tgt.x, tgt.y, world.tick)
                self.state = "seek"
                self._set_goal(world, me, (tgt.x, tgt.y))
                self.next_think = world.tick + config.TICK_RATE
            if not visible:
                self.state = "seek"
            return InputFrame(world.tick, throttle, turn, fire, traverse)
        if self.state == "engage" and tgt is not None and tgt.alive:
            visible = self._visible(world, me, tgt)
            # a shot meant to hit needs a clean path; a deliberate miss just needs sight
            path_ok = visible and (self.aimer.intent == "miss" or
                                   self._shot_path_clear(world, me, tgt))
            can_fire = path_ok and not self._friend_in_line(world, me, tgt)
            turn, fire = self.aimer.update(world, me, tgt, can_fire)
            if visible and world.is_loaded(me) and not fire:
                self.blocked_ticks += 1
            else:
                self.blocked_ticks = 0
            if self.blocked_ticks > 90:     # can't get a shot off: move to get a clean line
                self.blocked_ticks = 0
                self.memory = (tgt.x, tgt.y, world.tick)
                self.state = "seek"
                self._set_goal(world, me, (tgt.x, tgt.y))
                self.next_think = world.tick + config.TICK_RATE
            dist = math.hypot(tgt.x - me.x, tgt.y - me.y)
            facing = abs(_wrap(math.atan2(tgt.y - me.y, tgt.x - me.x) - me.angle))
            if self.p.keep_range:
                lo, hi = self.p.keep_range
                if dist > hi and facing < math.radians(30):
                    throttle = 1
                elif dist < lo:
                    throttle = -1
            if self.team.comms and self.p.level >= 5 and tgt.reload_ticks > 0 \
                    and dist > 14 and facing < math.radians(30):
                throttle = 1                # it just fired: push in while it reloads
            if not visible:
                self.state = "seek"
        else:
            throttle, turn = self._follow_path(world, me)
            if not self.path and self.state in ("seek", "patrol"):
                self.next_think = min(self.next_think, world.tick + 1)

        dodge = self._dodge(world, me)
        if dodge is not None:
            throttle = dodge
        override = self._unstuck(world, me, throttle, turn)
        if override is not None:
            throttle, turn = override
            fire = False
        if turret:
            traverse = self._idle_turret(world, me)
        return InputFrame(world.tick, throttle, turn, fire, traverse)
