"""Vehicle type registry (design doc §3.3, §6.5). The simulation reads every stat from here,
so new tanks later are mostly new data."""
from dataclasses import dataclass

import config


@dataclass(frozen=True)
class VehicleType:
    id: str
    name: str
    hit_points: float
    shell_damage: float
    speed: float            # blocks per second, forward
    reverse_factor: float   # reverse speed = speed * reverse_factor
    turn_rate: float        # degrees per second
    accel_time: float       # seconds from 0 to full speed
    reload_mult: float      # x the game's reload setting
    shell_speed: float      # blocks per second
    length: float           # hull, blocks
    width: float            # hull, blocks
    barrel: float           # how far the gun tip sticks out past the hull front, blocks
    points_mult: float      # scoring multiplier (design doc §10.1)

    @property
    def reverse_speed(self):
        return self.speed * self.reverse_factor


_MBT_SPEED = 3.5 * config.TANK_LENGTH

MBT = VehicleType(
    id="mbt",
    name="Main Battle Tank",
    hit_points=1.0,
    shell_damage=1.0,
    speed=_MBT_SPEED,
    reverse_factor=0.6,
    turn_rate=120.0,        # 33% slower than step 3 (playtest: taps turned too far)
    accel_time=0.15,
    reload_mult=1.0,
    shell_speed=4.0 * _MBT_SPEED,
    length=config.TANK_LENGTH,
    width=config.TANK_WIDTH,
    barrel=1.9,
    points_mult=1.0,
)

VEHICLES = {MBT.id: MBT}


def get(vehicle_id: str) -> VehicleType:
    return VEHICLES[vehicle_id]
