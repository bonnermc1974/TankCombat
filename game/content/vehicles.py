"""Vehicle type registry (design doc §3.3, §6.5). The simulation reads every stat from here,
so new tanks are mostly new data.

Three tank sizes plus a tank destroyer (D37-D40). Hit points and damage are in plain numbers:
a Medium shell (100) destroys a Medium tank (100 hp) in one hit.

            hp   damage  speed        hull    turret  reload  length    hits to kill S/M/L/TD
  Small     50    34     1.75 x Med   240/s   200/s   0.4 x   30 px        2 / 3 / 9 / 2
  Medium   100   100     0.8 x old    120/s    90/s   1.0 x   40 px        1 / 1 / 3 / 1
  Large    300   150     0.4 x Med     35/s    30/s   2.5 x   55 px        1 / 1 / 2 / 1
  TD        68   200     Medium        90/s    none   1.2 x   30 px        1 / 1 / 2 / 1

The turret turns on top of the hull, so their rates add up. TD armor is 68 so a Small kills it
in two hits (2 x 34).

Small damage is 34, not 33, so three hits really destroy a Medium (3 x 33 = 99 leaves 1 hp).
Speed, turning and reload were tuned with AI-vs-AI duels (levels 3, 5, 8; 100 duels per
pairing) until every pairing won 45-57%: the Small dies to one big hit but is hard to hit and
reloads fast; the Large hits hard but can't turn to track a tank circling it.
"""
from dataclasses import dataclass

import config


@dataclass(frozen=True)
class VehicleType:
    id: str
    name: str
    short: str              # one letter for compact text (high-score lines)
    hit_points: float
    shell_damage: float
    speed: float            # blocks per second, forward
    reverse_factor: float   # reverse speed = speed * reverse_factor
    turn_rate: float        # degrees per second (hull)
    turret_rate: float      # degrees per second the turret turns relative to the hull; 0 = no
    #                         turret (a tank destroyer aims by turning its hull)
    accel_time: float       # seconds from 0 to full speed
    reload_mult: float      # x the game's reload setting
    shell_speed: float      # blocks per second
    length: float           # hull, blocks
    width: float            # hull, blocks
    barrel: float           # how far the gun tip sticks out past the hull front, blocks
    pivot: float            # turret pivot, blocks ahead of the hull center (negative = behind)
    points_mult: float      # x kill value when an AI tank of this type is destroyed (§10.1)
    driver_mult: float      # x kill value when the player drives this type (§10.1)
    art: str = "tank"       # drawing: "tank" (turreted) or "td" (casemate tank destroyer)

    @property
    def reverse_speed(self):
        return self.speed * self.reverse_factor

    @property
    def size_scale(self):
        """Drawing scale relative to the Medium tank the art is drawn for."""
        return self.length / config.TANK_LENGTH

    @property
    def has_turret(self):
        return self.turret_rate > 0


_STEP4_SPEED = 3.5 * config.TANK_LENGTH        # the original tank speed, step 1-6
_MEDIUM_SPEED = 0.8 * _STEP4_SPEED             # D37: Medium is 20% slower than before
_SHELL_SPEED = 4.0 * _STEP4_SPEED              # shells keep their speed for every tank


def _size(px, gun_end=4.7):
    """Hull length/width/barrel for a tank `px` long on a 1080p screen (Medium = 40 px).
    gun_end is where the muzzle is in the art's coordinates (hull front = 2.8)."""
    k = px / 40.0
    return dict(length=config.TANK_LENGTH * k, width=config.TANK_WIDTH * k,
                barrel=(gun_end - 2.8) * k, pivot=-0.2 * k)


SMALL = VehicleType(
    id="small", name="Small Tank", short="S",
    hit_points=50, shell_damage=34,
    speed=1.75 * _MEDIUM_SPEED, reverse_factor=0.6, turn_rate=240.0, turret_rate=200.0,
    accel_time=0.12,
    reload_mult=0.4, shell_speed=_SHELL_SPEED,
    points_mult=1.0, driver_mult=1.0,       # balanced (D38), so no points adjustment
    **_size(30),
)

MBT = VehicleType(
    id="mbt", name="Medium Tank", short="M",
    hit_points=100, shell_damage=100,
    speed=_MEDIUM_SPEED, reverse_factor=0.6,
    turn_rate=120.0,        # 33% slower than step 3 (playtest: taps turned too far)
    turret_rate=90.0,
    accel_time=0.15, reload_mult=1.0, shell_speed=_SHELL_SPEED,
    points_mult=1.0, driver_mult=1.0,
    **_size(40),
)

LARGE = VehicleType(
    id="large", name="Large Tank", short="L",
    hit_points=300, shell_damage=150,
    speed=0.4 * _MEDIUM_SPEED, reverse_factor=0.6, turn_rate=35.0, turret_rate=30.0,
    accel_time=0.3,
    reload_mult=2.5, shell_speed=_SHELL_SPEED,
    points_mult=1.0, driver_mult=1.0,
    **_size(55),
)

TD = VehicleType(
    id="td", name="Tank Destroyer", short="D",
    hit_points=68,          # one Medium/Large hit, two Small hits (2 x 34 = 68)
    shell_damage=200,
    speed=_MEDIUM_SPEED, reverse_factor=0.6, turn_rate=90.0, turret_rate=0.0,
    accel_time=0.15, reload_mult=1.2, shell_speed=_SHELL_SPEED,
    points_mult=1.0, driver_mult=1.0, art="td",
    **_size(30, gun_end=5.6),
)

VEHICLES = {v.id: v for v in (SMALL, MBT, LARGE, TD)}
ORDER = [SMALL.id, MBT.id, LARGE.id, TD.id]   # also the network index of each type
DEFAULT = MBT.id


def get(vehicle_id: str) -> VehicleType:
    return VEHICLES.get(vehicle_id, MBT)


def index(vehicle_id: str) -> int:
    return ORDER.index(vehicle_id) if vehicle_id in ORDER else ORDER.index(DEFAULT)


def by_index(i: int) -> VehicleType:
    return VEHICLES[ORDER[i]] if 0 <= i < len(ORDER) else MBT


def valid(vehicle_id) -> str:
    return vehicle_id if vehicle_id in VEHICLES else DEFAULT
