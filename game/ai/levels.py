"""Per-level AI parameters (design doc §9.2). Level 1 and 10 are the anchors; levels in between
scale linearly unless a feature switches on at a level.

D41 (playtest: above level 5 was nearly unplayable): both anchors are 25% easier than before.
Speed/turn/reload multiplier 0.375 .. 0.9375 (was 0.5 .. 1.25), reaction time 1.33 .. 0.16 s
(was 1.0 .. 0.12), dodge chance up to 71% (was 95%); accuracy is in config.AI_ACCURACY."""
from dataclasses import dataclass


def _lerp(a, b, f):
    return a + (b - a) * f


@dataclass(frozen=True)
class LevelParams:
    level: int
    mult: float             # drive speed and turn rate vs a player: 0.375 at L1 .. 0.9375 at L10
    reaction_s: float       # how often it re-thinks (sees you, changes plan)
    seeks: bool             # goes after your last known position
    hunts: bool             # always hunting: patrols toward likely spots, keeps range
    keep_range: tuple       # (min, max) preferred fighting distance in blocks, or None
    reverses: bool          # backs up to waypoints behind it instead of turning around
    strafes: bool           # turreted tanks: circle sideways while shooting (hard to hit)
    dodge: float            # chance to dodge an incoming shell
    cover: bool             # hides while reloading, peeks out to shoot
    flank: bool             # approaches from the side
    ff_check: float         # chance it checks for a friendly tank in the line of fire
    wander: float           # chance per re-think to pick a random new patrol point


def params(level: int) -> LevelParams:
    level = max(1, min(10, int(level)))
    f = (level - 1) / 9
    return LevelParams(
        level=level,
        mult=_lerp(0.375, 0.9375, f),
        reaction_s=_lerp(1.0, 0.12, f) / 0.75,
        seeks=level >= 3,
        hunts=level >= 5,
        keep_range=(16, 50) if level >= 5 else None,
        reverses=level >= 6,
        strafes=level >= 6,
        dodge=0.0 if level < 4 else 0.75 * _lerp(0.25, 0.95, (level - 4) / 6),
        cover=level >= 7,
        flank=level >= 8,
        ff_check=min(1.0, 0.25 + level * 0.1),
        wander=_lerp(0.35, 0.05, f),
    )
