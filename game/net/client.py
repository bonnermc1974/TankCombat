"""Client session (design doc §4.1).

- Sends its input every tick (with the last 10 repeated, so a lost packet loses nothing).
- Predicts its own tank immediately, then corrects to each snapshot and replays the inputs the
  host hasn't applied yet (reconciliation).
- Draws everything else about INTERP_DELAY_TICKS in the past, interpolated between snapshots.
- Predicts its own shell so firing feels instant.
"""
from collections import deque
from dataclasses import replace
import logging
import math
import uuid

import config
from game.content import vehicles
from game.net import protocol
from game.net.reliable import ReliableChannel
from game.sim import mapgen
from game.sim.world import Settings, Shell, Tank, World, Wreck
from game.version import GAME_VERSION, PROTOCOL_VERSION


log = logging.getLogger("combat.client")


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp_angle(a, b, t):
    return a + ((b - a + math.pi) % math.tau - math.pi) * t


def _wreck(d):
    vt = vehicles.get(d["vehicle"])
    return Wreck(d["id"], d["tank_id"], d["color"], d["is_ai"], d["x"], d["y"], d["angle"],
                 vt.length / 2, vt.width / 2, d["created_tick"], vt.id, d.get("turret", 0.0))


class ClientSession:
    def __init__(self, transport, host_address, name, clock, input_fn=None,
                 vehicle=vehicles.DEFAULT):
        self.transport = transport
        self.host = host_address
        self.name = name
        self.vehicle = vehicles.valid(vehicle)
        self.clock = clock
        self.input_fn = input_fn          # fn(client, seq) -> InputFrame
        self.channel = ReliableChannel(transport, host_address, clock)
        self.state = "connecting"         # connecting / playing / rejected
        self.reject_reason = ""
        self.tank_id = None
        self.world = None                 # latest snapshot + predicted own tank
        self.view_world = None            # what gets drawn
        self.seed = None
        self.size_name = None
        self.roster = {}
        self.seq = 0
        self.pending = deque()            # (seq, InputFrame) not yet applied by the host
        self.recent = deque(maxlen=protocol.INPUT_REDUNDANCY)
        self.snapshots = []               # parsed snapshots, oldest first
        self.offset = None                # host tick ~= now * TICK_RATE + offset
        self.event_queue = []             # (tick, event) waiting for the render time
        self.ready_events = []            # events to hand to the renderer now
        self.ended_shells = set()
        self.pred_shell = None
        self.own_fire_seq = -10_000
        self.smooth = [0.0, 0.0]          # visual correction offset for own tank, decays
        self.send_times = {}
        self.rtt = None
        self.corrections = 0
        self.correction_dist = 0.0
        self.connected = False
        self.round = 1
        self.round_start_tick = 0
        self.map_version = 0              # bumps when the map changes (renderer rebuilds)
        self.score = {"score": 0, "kills": 0, "round": 1, "values": {}}
        self.banners = []                 # [text, until host tick, (x, y) or None]
        self.game_over = None
        # LAN / multiplayer
        self.token = uuid.uuid4().hex     # lets the host give us our slot back on reconnect
        self.match = "playing"            # lobby / playing / over / abandoned
        self.last_recv = None
        self.link_lost_at = None          # local time the host went silent
        self.paused = None                # {"name", "until": local time} while paused
        self.ghosts = {}                  # tank id -> local time its ghost window ends
        self.mp = None                    # multiplayer scoreboard
        self.results = None               # match results
        self.left = {}                    # tank id -> name of players who left
        self.net_rtt = None               # pure network round trip (ping/pong)
        self.next_ping = 0.0
        self.snapshots_in = 0

    def connect(self):
        """Send HELLO (resent by the reliable channel until the host answers)."""
        if not self.connected:
            self.connected = True
            self.channel.send({"t": "hello", "name": self.name, "version": GAME_VERSION,
                               "protocol": PROTOCOL_VERSION, "token": self.token,
                               "vehicle": self.vehicle})

    def change_vehicle(self, vehicle):
        """Ask the host for another tank (only works in the lobby)."""
        self.vehicle = vehicle
        if self.tank_id is not None:
            self.channel.send({"t": "vehicle", "vehicle": vehicle})

    # --- receiving -------------------------------------------------------------------------
    def _on_message(self, msg):
        t = msg.get("t")
        if t in ("welcome", "pause", "resume", "abandoned", "ghost", "unghost", "left",
                 "match_over", "lobby"):
            log.info("%s <- %s %s", self.name, t,
                     {k: v for k, v in msg.items() if k in ("name", "tank", "seconds", "state",
                                                          "winner", "tank_id")})
        if t == "welcome":
            self.tank_id = msg["tank_id"]
            self.seed, self.size_name = msg["seed"], msg["size"]
            md = mapgen.generate(self.seed, self.size_name)
            settings = Settings(msg["reload_s"])
            self.world = mapgen.make_world(md, settings)
            self.view_world = World(md.size, md.buildings, md.spawns, settings)
            self.world.tick = msg["tick"]
            self.round = msg.get("round", 1)
            self.round_start_tick = msg.get("start_tick", 0)
            self.match = msg.get("state", "playing")
            self.token = msg.get("token") or self.token
            self.map_version += 1
            self.snapshots.clear()
            self.pending.clear()
            self.state = "playing"
        elif t == "lobby":
            self.match = "lobby"
            self.results = None
            self.round_start_tick = 1 << 31
        elif t == "pause":
            self.paused = {"name": msg["name"], "until": self.clock() + msg["seconds"]}
        elif t == "resume":
            self.paused = None
            self.round_start_tick = msg["start_tick"]
            self.offset = None              # host ticks stood still: re-learn the clock
            self.snapshots.clear()
        elif t == "abandoned":
            self.paused = None
            self.match = "abandoned"
        elif t == "ghost":
            self.ghosts[msg["tank"]] = self.clock() + msg["seconds"]
        elif t == "unghost":
            self.ghosts.pop(msg["tank"], None)
        elif t == "left":
            self.ghosts.pop(msg["tank"], None)
            self.left[msg["tank"]] = msg["name"]
        elif t == "mp_score":
            self.mp = msg
        elif t == "match_over":
            self.match = "over"
            self.results = msg
        elif t == "round":
            self._new_round(msg)
        elif t == "score":
            self.score = {"score": msg["score"], "kills": msg["kills"], "round": msg["round"],
                          "values": {int(k): v for k, v in msg["values"].items()}}
        elif t == "banner":
            where = (msg["x"], msg["y"]) if "x" in msg else None
            self.banners.append([msg["text"], self.host_tick_now() + msg["ticks"], where])
        elif t == "game_over":
            self.game_over = msg
        elif t == "reject":
            self.state = "rejected"
            self.reject_reason = msg.get("reason", "")
            log.warning("%s rejected: %s", self.name, self.reject_reason)
        elif t == "roster":
            self.roster = {int(k): v for k, v in msg["roster"].items()}
        elif t == "events":
            for e in msg["events"]:
                self._on_event(msg["tick"], e)

    def _new_round(self, msg):
        self.match = "playing"
        self.results = None
        self.round = msg["round"]
        self.round_start_tick = msg["start_tick"]
        if msg["seed"] != self.seed:
            self.seed = msg["seed"]
            md = mapgen.generate(self.seed, self.size_name)
            for w in (self.world, self.view_world):
                w.buildings, w.spawns = md.buildings, md.spawns
        self.world.wrecks, self.world.shells = [], []
        self.snapshots.clear()
        self.event_queue.clear()
        self.ended_shells.clear()
        self.pred_shell = None
        self.smooth = [0.0, 0.0]
        own = self.world.tanks.get(self.tank_id)
        if own is not None:                 # back to the spawn until the next snapshot
            own.x, own.y, own.angle = self.world.spawns[own.spawn_index]
            own.prev_x, own.prev_y, own.prev_angle = own.x, own.y, own.angle
            own.turret = own.prev_turret = 0.0
            own.alive, own.speed, own.reload_ticks, own.shell_in_flight = True, 0.0, 0, False
        self.pending.clear()
        self.map_version += 1

    def countdown(self):
        """Seconds left before the round starts (0 when playing)."""
        if self.match != "playing" or self.offset is None:
            return 0.0
        left = (self.round_start_tick - self.host_tick_now()) / config.TICK_RATE
        return max(0.0, left)

    def _on_event(self, tick, e):
        kind = e["type"]
        mine = self.tank_id
        if kind == "fire" and e.get("tank") == mine:
            return                                    # already shown by prediction
        owners = e.get("owners") or [e.get("owner")]
        if mine is not None and mine in owners and kind != "tank_destroyed":
            # my own shell ended: that is "now" for me, not render time
            if self.pred_shell is not None:
                self.pred_shell = None
                self.ready_events.append(e)
            elif kind in ("hit_tank", "shell_cancel"):
                self.ready_events.append(e)
            for sid in e.get("shells") or [e.get("shell")]:
                self.ended_shells.add(sid)
            return
        self.event_queue.append((tick, e))

    def _on_snapshot(self, snap):
        if snap.get("round", self.round) != self.round:
            return                                    # from the previous round's map
        if self.snapshots and snap["tick"] <= self.snapshots[-1]["tick"]:
            return                                    # old or duplicate
        now = self.clock()
        sample = snap["tick"] - now * config.TICK_RATE
        if self.offset is None or sample > self.offset:
            self.offset = sample
        else:
            self.offset += (sample - self.offset) * 0.02
        self.snapshots.append(snap)
        if len(self.snapshots) > 30:
            del self.snapshots[:-30]
        ack = snap["ack"]
        if ack is not None and ack in self.send_times:
            sample_rtt = now - self.send_times[ack]
            self.rtt = sample_rtt if self.rtt is None else self.rtt * 0.9 + sample_rtt * 0.1
        for s in [s for s in self.send_times if ack is not None and s <= ack]:
            del self.send_times[s]
        self._apply_snapshot(snap)

    def _apply_snapshot(self, snap):
        w = self.world
        w.tick = snap["tick"]
        for tid, d in snap["tanks"].items():
            t = w.tanks.get(tid)
            vt = vehicles.get(d["vehicle"])
            if t is None or t.vtype is not vt:
                t = Tank(tid, d["color"], d["is_ai"], vt, d["x"], d["y"], d["angle"],
                         hp=vt.hit_points)
                w.tanks[tid] = t
            t.hp = d["hp"]                          # the host decides damage, even our own
            if tid == self.tank_id:
                continue
            for k in ("x", "y", "angle", "speed", "alive", "reload_ticks", "shell_in_flight",
                      "turning", "track_l", "track_r", "last_fire_tick", "ghost", "retired",
                      "turret", "traversing"):
                setattr(t, k, d[k])
            t.prev_x, t.prev_y, t.prev_angle = t.x, t.y, t.angle
            t.prev_turret = t.turret
        w.wrecks = [_wreck(d) for d in snap["wrecks"].values()]
        self._reconcile(snap)

    def _reconcile(self, snap):
        own = self.world.tanks.get(self.tank_id)
        d = snap["tanks"].get(self.tank_id)
        if own is None or d is None:
            return
        before = (own.x, own.y)
        for k in ("x", "y", "angle", "speed", "alive", "reload_ticks", "shell_in_flight",
                  "track_l", "track_r", "ghost", "retired", "turret"):
            setattr(own, k, d[k])
        ack = snap["ack"]
        while self.pending and ack is not None and self.pending[0][0] <= ack:
            self.pending.popleft()
        for _, f in self.pending:
            self.world.predict_tank(own, f)
        dx, dy = before[0] - own.x, before[1] - own.y
        err = math.hypot(dx, dy)
        if err > 0.02:
            self.corrections += 1
            self.correction_dist += err
            if err < 6.0:                 # small: glide; large: snap
                self.smooth[0] += dx
                self.smooth[1] += dy
            else:
                self.smooth = [0.0, 0.0]

    def _receive(self):
        for _, data in self.transport.poll():
            if not data:
                continue
            self.last_recv = self.clock()
            if self.link_lost_at is not None:
                log.warning("%s: host is back after %.1f s", self.name,
                            self.last_recv - self.link_lost_at)
            self.link_lost_at = None
            kind = data[0]
            if kind in (protocol.RELIABLE, protocol.ACK):
                for msg in self.channel.on_packet(data):
                    self._on_message(msg)
            elif kind == protocol.SNAPSHOT and self.state == "playing":
                self.snapshots_in += 1
                self._on_snapshot(protocol.unpack_snapshot(data))
            elif kind == protocol.PONG:
                sample = self.clock() - protocol.unpack_ping(data)
                self.net_rtt = sample if self.net_rtt is None else \
                    self.net_rtt * 0.8 + sample * 0.2

    # --- tick ------------------------------------------------------------------------------
    def stats(self):
        snap_age = None
        if self.snapshots and self.offset is not None:
            snap_age = (self.host_tick_now() - self.snapshots[-1]["tick"]) / config.TICK_RATE
        return (f"{self.name}: {self.state}/{self.match} net "
                f"{'-' if self.net_rtt is None else round(self.net_rtt * 1000)} ms, input lag "
                f"{'-' if self.rtt is None else round(self.rtt * 1000)} ms, corrections "
                f"{self.corrections}, pending {len(self.pending)}, last snapshot "
                f"{'-' if snap_age is None else round(snap_age * 1000)} ms ago, unacked "
                f"{len(self.channel.unacked)}")

    def link_lost_for(self):
        """Seconds since the host went silent (None if the link is fine)."""
        if self.link_lost_at is None:
            return None
        return self.clock() - self.link_lost_at

    def frozen(self):
        """True when the host isn't taking inputs: lobby, countdown, pause, match over."""
        if self.match != "playing" or self.paused is not None or self.link_lost_at is not None:
            return True
        return self.offset is not None and self.host_tick_now() < self.round_start_tick

    def tick(self):
        self._receive()
        now = self.clock()
        if self.state == "playing" and self.last_recv is not None and \
                self.link_lost_at is None and now - self.last_recv > config.LINK_TIMEOUT_S:
            self.link_lost_at = self.last_recv + config.LINK_TIMEOUT_S
            log.warning("%s: nothing from the host for %.1f s", self.name,
                        now - self.last_recv)
        lost = self.link_lost_for()
        if lost is not None and lost > config.RECONNECT_WINDOW_S + 5 and \
                self.state == "playing":
            self.state = "host_lost"
        if self.connected and now >= self.next_ping and self.state != "rejected":
            self.next_ping = now + 0.5
            self.transport.send(self.host, protocol.pack_ping(now))
        if self.state == "playing":
            self.seq += 1
            f = self.input_fn(self, self.seq) if self.input_fn else None
            f = replace(f, tick=self.seq) if f is not None else protocol.InputFrame(self.seq)
            if self.frozen():
                f = protocol.InputFrame(self.seq)     # the host ignores inputs right now
            self.pending.append((self.seq, f))
            if len(self.pending) > 240:
                self.pending.popleft()
            self.recent.append(f)
            self.send_times[self.seq] = self.clock()
            self.transport.send(self.host, protocol.pack_inputs(list(self.recent)))
            self._predict(f)
        self.channel.update()
        decay = 0.85
        self.smooth[0] *= decay
        self.smooth[1] *= decay

    def _predict(self, f):
        own = self.world.tanks.get(self.tank_id)
        if own is None:
            return
        if self.world.predict_tank(own, f):
            self.own_fire_seq = self.seq
            tip_x, tip_y = own.barrel_tip()
            a = own.aim_angle
            self.ready_events.append({"type": "fire", "tank": own.id, "x": tip_x, "y": tip_y,
                                      "angle": a})
            vx = math.cos(a) * own.vtype.shell_speed
            vy = math.sin(a) * own.vtype.shell_speed
            shell = Shell(-1, own.id, tip_x, tip_y, vx, vy, own.vtype.shell_damage, tip_x, tip_y)
            px, py = own.pivot()
            hit = self.world._first_hit(shell, px, py, tip_x, tip_y)
            self.pred_shell = None if hit else shell
        s = self.pred_shell
        if s is not None:
            s.prev_x, s.prev_y = s.x, s.y
            x1, y1 = s.x + s.vx * config.TICK, s.y + s.vy * config.TICK
            hit = self.world._first_hit(s, s.x, s.y, x1, y1)
            if hit is None:
                s.x, s.y = x1, y1
            else:
                t = hit[0]
                s.x += (x1 - s.x) * t
                s.y += (y1 - s.y) * t
                self.pred_shell = None
                if hit[1] != "tank":       # a tank hit waits for the host's verdict
                    self.ready_events.append({"type": "hit_" + hit[1], "x": s.x, "y": s.y})

    # --- view ------------------------------------------------------------------------------
    def host_tick_now(self):
        if self.offset is None:
            return 0.0
        return self.clock() * config.TICK_RATE + self.offset

    def render_tick(self):
        return self.host_tick_now() - config.INTERP_DELAY_TICKS

    @property
    def ping_ms(self):
        return None if self.rtt is None else self.rtt * 1000

    def view(self):
        """Returns (world to draw, events to show now). The own tank uses prediction (the
        renderer's alpha applies to it); everything else is interpolated at render time."""
        if self.state != "playing" or not self.snapshots:
            return None, []
        rt = self.render_tick()
        snaps = self.snapshots
        a = b = snaps[0]
        for s in snaps:
            if s["tick"] <= rt:
                a = s
            else:
                b = s
                break
        else:
            b = a
        span = b["tick"] - a["tick"]
        frac = 0.0 if span <= 0 else max(0.0, min(1.0, (rt - a["tick"]) / span))

        vw = self.view_world
        vw.tick = int(rt)
        seen = set()
        for tid, da in a["tanks"].items():
            seen.add(tid)
            t = vw.tanks.get(tid)
            vt = vehicles.get(da["vehicle"])
            if t is None or t.vtype is not vt:
                t = Tank(tid, da["color"], da["is_ai"], vt, da["x"], da["y"], da["angle"],
                         hp=vt.hit_points)
                vw.tanks[tid] = t
            t.hp = (b["tanks"].get(tid) or da)["hp"]
            if tid == self.tank_id:
                own = self.world.tanks[tid]
                t.x, t.y, t.angle = own.x + self.smooth[0], own.y + self.smooth[1], own.angle
                t.prev_x = own.prev_x + self.smooth[0]
                t.prev_y = own.prev_y + self.smooth[1]
                t.prev_angle = own.prev_angle
                t.turret, t.prev_turret = own.turret, own.prev_turret
                for k in ("alive", "speed", "reload_ticks", "shell_in_flight", "turning",
                          "track_l", "track_r", "traversing"):
                    setattr(t, k, getattr(own, k))
                t.alive = da["alive"] and own.alive
                t.ghost, t.retired = da["ghost"], da["retired"]
                t.last_fire_tick = vw.tick - (self.seq - self.own_fire_seq)
                continue
            db = b["tanks"].get(tid, da)
            t.x = _lerp(da["x"], db["x"], frac)
            t.y = _lerp(da["y"], db["y"], frac)
            t.angle = _lerp_angle(da["angle"], db["angle"], frac) % math.tau
            t.turret = _lerp_angle(da["turret"], db["turret"], frac)
            t.prev_x, t.prev_y, t.prev_angle = t.x, t.y, t.angle
            t.prev_turret = t.turret
            t.track_l = _lerp(da["track_l"], db["track_l"], frac)
            t.track_r = _lerp(da["track_r"], db["track_r"], frac)
            for k in ("alive", "speed", "reload_ticks", "shell_in_flight", "turning",
                      "last_fire_tick", "ghost", "retired", "traversing"):
                setattr(t, k, da[k])
        for tid in [k for k in vw.tanks if k not in seen]:
            del vw.tanks[tid]

        shells = []
        for sid, sa in a["shells"].items():
            if sid in self.ended_shells or sa["owner"] == self.tank_id:
                continue
            sb = b["shells"].get(sid)
            if sb is not None:
                x, y = _lerp(sa["x"], sb["x"], frac), _lerp(sa["y"], sb["y"], frac)
            else:
                dt = (rt - a["tick"]) / config.TICK_RATE
                x, y = sa["x"] + sa["vx"] * dt, sa["y"] + sa["vy"] * dt
            shells.append(Shell(sid, sa["owner"], x, y, sa["vx"], sa["vy"], 1.0, x, y))
        if self.pred_shell is not None:
            shells.append(self.pred_shell)
        vw.shells = shells
        vw.wrecks = [_wreck(d) for d in a["wrecks"].values()]

        out = self.ready_events
        self.ready_events = []
        due = [e for (tk, e) in self.event_queue if tk <= rt]
        self.event_queue = [(tk, e) for (tk, e) in self.event_queue if tk > rt]
        for e in due:
            for sid in e.get("shells") or [e.get("shell")]:
                if sid is not None:
                    self.ended_shells.add(sid)
        if len(self.ended_shells) > 500:
            self.ended_shells = set(sorted(self.ended_shells)[-200:])
        return vw, out + due
