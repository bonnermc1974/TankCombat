"""AI aiming with per-level accuracy (design doc §9.2).

Before each shot the AI rolls whether this shot is *meant* to hit (AI_ACCURACY by level).
- Hit shot: aim at the target (leading it, for higher levels) and fire only when the gun's line
  actually crosses the target.
- Miss shot: aim just off the target by a random margin and fire when the line misses it.
The AI uses the same controls as a player (turn -1/0/+1), so it can't snap to an exact angle.
"""
import math

import config
from game.sim import geom



def turn_step(tank):
    """How far the tank turns in one tick, radians."""
    return math.radians(tank.vtype.turn_rate * tank.turn_mult) / config.TICK_RATE


def lead_factor(level):
    return 1.0 if level >= config.AI_LEAD_FROM_LEVEL else 0.0


def _wrap(a):
    return (a + math.pi) % math.tau - math.pi


class Aimer:
    def __init__(self, level, rng):
        self.level = level
        self.rng = rng
        self.intent = None          # "hit" or "miss" for the next shot
        self.miss_side = 1
        self.miss_extra = 0.0       # radians beyond the target's edge
        self.waited = 0
        self.shots = {"hit": 0, "miss": 0}

    def _roll(self):
        self.intent = "hit" if self.rng.random() < config.AI_ACCURACY[self.level] else "miss"
        self.miss_side = self.rng.choice((-1, 1))
        self.miss_extra = math.radians(self.rng.uniform(1.5, 7.0))
        self.waited = 0

    def predicted_target(self, world, me, target):
        """Where the target will be when a shell fired now arrives. Levels 1-2 don't lead;
        levels 3+ lead straight ahead; levels 8+ also follow the target's turning."""
        k = lead_factor(self.level)
        if k <= 0 or (target.speed == 0 and target.turning == 0):
            return target.x, target.y
        turn_rate = 0.0
        if self.level >= config.AI_TURN_LEAD_FROM_LEVEL:
            turn_rate = math.radians(target.vtype.turn_rate * target.turn_mult) * target.turning
        x, y, a = target.x, target.y, target.angle
        t = math.hypot(x - me.x, y - me.y) / me.vtype.shell_speed
        for _ in range(2):          # refine: flight time depends on where the target will be
            x, y, a = target.x, target.y, target.angle
            steps = max(1, int(t * 20))
            dt = t / steps
            for _ in range(steps):
                a += turn_rate * dt
                x += math.cos(a) * target.speed * dt
                y += math.sin(a) * target.speed * dt
            t = math.hypot(x - me.x, y - me.y) / me.vtype.shell_speed
        return target.x + (x - target.x) * k, target.y + (y - target.y) * k

    def update(self, world, me, target, can_fire=True):
        """Returns (turn, fire) for this tick. can_fire=False (no line of sight) keeps aiming
        but holds the shot."""
        px, py = self.predicted_target(world, me, target)
        dist = math.hypot(px - me.x, py - me.y)
        aim = math.atan2(py - me.y, px - me.x)
        loaded = world.is_loaded(me)
        if loaded and self.intent is None:
            self._roll()
        if self.intent == "miss":
            half = math.atan2(math.hypot(target.hl, target.hw) + config.SHELL_RADIUS,
                              max(dist, 1e-6))
            aim += self.miss_side * (half + self.miss_extra)
        diff = _wrap(aim - me.angle)
        step_half = turn_step(me) * 0.55
        turn = 0 if abs(diff) < step_half else (1 if diff > 0 else -1)
        if not loaded or not can_fire:
            return turn, False

        # would a shell fired right now cross the (predicted) target?
        reach = dist + 20
        ex = me.x + math.cos(me.angle) * reach
        ey = me.y + math.sin(me.angle) * reach
        crosses = geom.segment_obb(me.x, me.y, ex, ey, px, py, target.angle, target.hl,
                                   target.hw, config.SHELL_RADIUS) is not None
        fire = False
        if self.intent == "hit":
            self.waited += 1
            patience = config.AI_AIM_PATIENCE_S * config.TICK_RATE
            fire = crosses or (self.waited > patience and abs(diff) < step_half)
        else:
            near = geom.segment_obb(me.x, me.y, ex, ey, px, py, target.angle, target.hl + 0.6,
                                    target.hw + 0.6, config.SHELL_RADIUS) is not None
            fire = not near and abs(diff) < step_half
        if fire:
            self.shots[self.intent] += 1
            self.intent = None
        return turn, fire
