"""Wire format (design doc §4.2).

Hot paths (inputs every tick, snapshots 30 times a second) are packed binary. Control messages
(hello, welcome, roster, events) are JSON inside the reliable channel.
"""
import json
import struct

import config
from game.content import vehicles
from game.sim.inputs import SIZE as INPUT_SIZE, InputFrame

INPUT, SNAPSHOT, RELIABLE, ACK, PING, PONG = 1, 2, 3, 4, 5, 6

COLORS = tuple(config.HUMAN_COLORS) + (config.AI_COLOR,)
NO_ACK = 0xFFFFFFFF
INPUT_REDUNDANCY = 10       # each input packet repeats the last N inputs


# --- inputs ------------------------------------------------------------------------------

def pack_inputs(frames):
    frames = frames[-INPUT_REDUNDANCY:]
    return struct.pack("<BB", INPUT, len(frames)) + b"".join(f.pack() for f in frames)


def unpack_inputs(data):
    n = data[1]
    return [InputFrame.unpack(data[2 + i * INPUT_SIZE: 2 + (i + 1) * INPUT_SIZE])
            for i in range(n)]


# --- snapshots ---------------------------------------------------------------------------

_HDR = struct.Struct("<BIIHBBB")            # type, tick, ack_seq, round, n_tanks, n_shells,
#                                             n_wrecks
_TANK = struct.Struct("<HBBffffHIffBHfb")   # id, flags, color, x, y, angle, speed, reload,
#                                             last_fire_tick, track_l, track_r, vehicle, hp,
#                                             turret, traversing
_SHELL = struct.Struct("<IHffff")           # id, owner, x, y, vx, vy
_WRECK = struct.Struct("<IHBBfffIBf")       # id, tank_id, color, is_ai, x, y, angle, created,
#                                             vehicle, turret


def pack_snapshot(world, ack_seq, round_no=1):
    parts = [_HDR.pack(SNAPSHOT, world.tick, NO_ACK if ack_seq is None else ack_seq,
                       round_no, len(world.tanks), len(world.shells), len(world.wrecks))]
    for t in world.tanks.values():
        flags = (1 if t.alive else 0) | (2 if t.is_ai else 0) | (4 if t.shell_in_flight else 0)
        flags |= (8 if t.turning > 0 else 0) | (16 if t.turning < 0 else 0)
        flags |= (32 if t.ghost else 0) | (64 if t.retired else 0)
        parts.append(_TANK.pack(t.id, flags, COLORS.index(t.color), t.x, t.y, t.angle, t.speed,
                                t.reload_ticks, max(0, t.last_fire_tick), t.track_l, t.track_r,
                                vehicles.index(t.vtype.id), int(round(max(0.0, t.hp))),
                                t.turret, t.traversing))
    for s in world.shells:
        parts.append(_SHELL.pack(s.id, s.owner, s.x, s.y, s.vx, s.vy))
    for w in world.wrecks:
        parts.append(_WRECK.pack(w.id, w.tank_id, COLORS.index(w.color), int(w.is_ai), w.x, w.y,
                                 w.angle, w.created_tick, vehicles.index(w.vehicle), w.turret))
    return b"".join(parts)


def unpack_snapshot(data):
    _, tick, ack, round_no, nt, ns, nw = _HDR.unpack_from(data, 0)
    off = _HDR.size
    tanks, shells, wrecks = {}, {}, {}
    for _ in range(nt):
        (tid, flags, color, x, y, a, speed, reload, lft, tl, tr, veh, hp, tur, trav) = \
            _TANK.unpack_from(data, off)
        off += _TANK.size
        turning = 1 if flags & 8 else (-1 if flags & 16 else 0)
        tanks[tid] = dict(id=tid, alive=bool(flags & 1), is_ai=bool(flags & 2),
                          shell_in_flight=bool(flags & 4), turning=turning, color=COLORS[color],
                          ghost=bool(flags & 32), retired=bool(flags & 64),
                          x=x, y=y, angle=a, speed=speed, reload_ticks=reload,
                          last_fire_tick=lft, track_l=tl, track_r=tr,
                          vehicle=vehicles.by_index(veh).id, hp=float(hp),
                          turret=tur, traversing=trav)
    for _ in range(ns):
        sid, owner, x, y, vx, vy = _SHELL.unpack_from(data, off)
        off += _SHELL.size
        shells[sid] = dict(id=sid, owner=owner, x=x, y=y, vx=vx, vy=vy)
    for _ in range(nw):
        wid, tank_id, color, is_ai, x, y, a, created, veh, tur = _WRECK.unpack_from(data, off)
        off += _WRECK.size
        wrecks[wid] = dict(id=wid, tank_id=tank_id, color=COLORS[color], is_ai=bool(is_ai),
                           x=x, y=y, angle=a, created_tick=created,
                           vehicle=vehicles.by_index(veh).id, turret=tur)
    return {"tick": tick, "ack": None if ack == NO_ACK else ack, "round": round_no,
            "tanks": tanks,
            "shells": shells, "wrecks": wrecks}


# --- ping (pure network round trip, design doc: latency notes) -------------------------------

def pack_ping(t):
    return struct.pack("<Bd", PING, t)


def unpack_ping(data):
    return struct.unpack_from("<d", data, 1)[0]


# --- reliable channel framing --------------------------------------------------------------

def pack_reliable(seq, message: dict):
    return struct.pack("<BI", RELIABLE, seq) + json.dumps(message, separators=(",", ":")).encode()


def unpack_reliable(data):
    seq = struct.unpack_from("<I", data, 1)[0]
    return seq, json.loads(data[5:].decode())


def pack_ack(cumulative):
    return struct.pack("<BI", ACK, cumulative)


def unpack_ack(data):
    return struct.unpack_from("<I", data, 1)[0]
