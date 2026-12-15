"""Single-player kill values (design doc §10.1)."""
import config

AI_COUNT_FACTOR = {1: 1.00, 2: 1.15, 3: 1.30}


def reload_factor(reload_s):
    return max(0.6, min(1.8, (reload_s / config.DEFAULT_RELOAD_S) ** 0.5))


def kill_value(level, comms=False, reload_s=config.DEFAULT_RELOAD_S, ai_count=1,
               points_mult=1.0):
    v = 1000 * level
    v *= 1.25 if comms else 1.0
    v *= reload_factor(reload_s)
    v *= AI_COUNT_FACTOR.get(ai_count, 1.30)
    v *= points_mult
    return int(round(v / 10.0)) * 10
