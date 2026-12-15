"""InputFrame: the plain-data control input for one tank for one tick (design doc §3.2).

Keyboard, gamepad, remote players and AI all produce these; the simulation can't tell
them apart.
"""
from dataclasses import dataclass
import struct

_FMT = "<IB"   # tick (uint32), flags (uint8)
SIZE = struct.calcsize(_FMT)


@dataclass(frozen=True)
class InputFrame:
    tick: int = 0
    throttle: int = 0   # -1 reverse, 0 none, +1 forward
    turn: int = 0       # -1 left (counter-clockwise on screen), +1 right
    fire: bool = False  # trigger held
    traverse: int = 0   # turret: -1 left (counter-clockwise), +1 right. Ignored without a turret

    def pack(self) -> bytes:
        flags = 0
        if self.throttle > 0:
            flags |= 1
        elif self.throttle < 0:
            flags |= 2
        if self.turn > 0:
            flags |= 4
        elif self.turn < 0:
            flags |= 8
        if self.fire:
            flags |= 16
        if self.traverse > 0:
            flags |= 32
        elif self.traverse < 0:
            flags |= 64
        return struct.pack(_FMT, self.tick & 0xFFFFFFFF, flags)

    @classmethod
    def unpack(cls, data: bytes) -> "InputFrame":
        tick, flags = struct.unpack(_FMT, data[:SIZE])
        throttle = 1 if flags & 1 else (-1 if flags & 2 else 0)
        turn = 1 if flags & 4 else (-1 if flags & 8 else 0)
        traverse = 1 if flags & 32 else (-1 if flags & 64 else 0)
        return cls(tick, throttle, turn, bool(flags & 16), traverse)


NEUTRAL = InputFrame()
