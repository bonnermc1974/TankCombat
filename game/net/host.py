"""Host session: runs the authoritative simulation (design doc §4.1, §4.7).

Clients send inputs every tick; the host applies them in order, one per tick, steps the world,
and sends snapshots (30 Hz) plus reliable events. AI tanks run here.

Connections: a client that sends nothing for 2 s is "lost".
- 2 humans in the match: the game pauses for everyone for up to 30 s; if the player is back,
  a countdown resumes play, otherwise the match is abandoned with no winner.
- 3+ humans: the lost player's tank becomes a ghost (frozen, can't be hit, not solid) for up
  to 30 s; if they don't return the tank is retired for the rest of the match.
- A client that reconnects with its session token gets its slot, tank and score back.
"""
from dataclasses import replace
import logging
import random
import uuid

import config
from game.content import vehicles
from game.net import protocol
from game.net.reliable import ReliableChannel
from game.sim import mapgen
from game.sim.inputs import NEUTRAL
from game.version import GAME_VERSION, PROTOCOL_VERSION

FOREVER = 1 << 31
log = logging.getLogger("combat.host")


class HostPeer:
    def __init__(self, address, channel, now):
        self.address = address
        self.channel = channel
        self.joined = False
        self.name = "?"
        self.token = None
        self.tank_id = None
        self.queue = {}             # seq -> InputFrame, not yet applied
        self.last_seq = None        # last applied input seq
        self.last_input = NEUTRAL
        self.starved = 0            # ticks with no new input (input repeated)
        self.skipped = 0            # inputs dropped to catch up
        self.buffer = 1             # inputs to hold back against jitter (adapts)
        self.refilling = False
        self.calm_ticks = 0
        self.last_recv = now
        self.connected = True
        self.lost_at = None
        self.retired = False
        self.unghost = False        # back from ghost mode: solid again once nothing overlaps


class HostSession:
    def __init__(self, transport, mapdata, settings, clock, seed=None, lobby=False,
                 max_humans=4):
        self.transport = transport
        self.clock = clock
        self.mapdata = mapdata
        self.world = mapgen.make_world(mapdata, settings)
        self.peers = {}
        self.local_inputs = {}      # tank_id -> fn(world) -> InputFrame (AI)
        self.rng = random.Random(seed)
        self.free_spawns = [0, 1, 2, 3]
        colors = list(config.HUMAN_COLORS)
        self.rng.shuffle(colors)
        self.free_colors = colors
        self.roster = {}            # tank_id -> {"name", "color", "is_ai", "level"}
        self.snapshot_every = max(1, round(config.TICK_RATE / config.SNAPSHOT_RATE))
        self.round = 1
        self.max_humans = max_humans
        self.state = "lobby" if lobby else "playing"    # lobby / playing / abandoned
        self.freeze_until = FOREVER if lobby else 0     # host tick when the countdown ends
        self.paused = False
        self.pause_deadline = None
        self.rules = None           # game rules, or None for a sandbox
        self.host_id = uuid.uuid4().hex[:12]
        self.frames = 0

    # --- queries ---------------------------------------------------------------------------
    def humans(self, include_retired=False):
        return [p for p in self.peers.values()
                if p.joined and (include_retired or not p.retired)]

    def info(self):
        """Beacon contents for LAN discovery (design doc §4.4)."""
        return {"game": "Combat", "id": self.host_id, "version": GAME_VERSION,
                "protocol": PROTOCOL_VERSION, "type": "tank_combat",
                "size": self.mapdata.size_name, "humans": len(self.humans()),
                "max_humans": self.max_humans,
                "ai": sum(1 for r in self.roster.values() if r["is_ai"]),
                "state": self.state, "port": getattr(self.transport, "port", None)}

    # --- players ---------------------------------------------------------------------------
    def _take_spawn(self):
        return self.free_spawns.pop(0) if self.free_spawns else 0

    def add_ai(self, name, input_fn, level=None, vehicle=vehicles.DEFAULT):
        # AI takes spawns from the end, so humans get left/right (opposite) first
        spawn = self.free_spawns.pop() if self.free_spawns else 0
        vehicle = vehicles.valid(vehicle)
        tank = self.world.add_tank(config.AI_COLOR, True, spawn, vehicle)
        self.local_inputs[tank.id] = input_fn
        self.roster[tank.id] = {"name": name, "color": config.AI_COLOR, "is_ai": True,
                                "level": level, "vehicle": vehicle}
        self.send_roster()
        return tank

    def send_roster(self):
        self._broadcast({"t": "roster", "roster": self._roster_json()})

    def broadcast(self, msg):
        self._broadcast(msg)

    def start_round(self, seed=None):
        """New round: (optionally) a new map from `seed`, every tank back at its spawn,
        then a countdown before inputs count."""
        w = self.world
        if seed is not None and seed != self.mapdata.seed:
            self.mapdata = mapgen.generate(seed, self.mapdata.size_name)
            w.buildings, w.spawns = self.mapdata.buildings, self.mapdata.spawns
        w.shells, w.wrecks = [], []
        for t in w.tanks.values():
            if t.retired:
                continue
            w.respawn(t, w.spawns[t.spawn_index])
        self.round += 1
        self.state = "playing"
        self.freeze_until = w.tick + round(config.COUNTDOWN_S * config.TICK_RATE)
        self._broadcast({"t": "round", "round": self.round, "seed": self.mapdata.seed,
                         "start_tick": self.freeze_until})
        log.info("round %d starts, map seed %d", self.round, self.mapdata.seed)

    def to_lobby(self):
        """Back to the lobby (after a match, or an abandoned one). Players who left the
        match are removed so their slots are free again."""
        self.state = "lobby"
        self.paused = False
        self.freeze_until = FOREVER
        for peer in list(self.peers.values()):
            if peer.joined and peer.retired:
                self._remove(peer)
        log.info("back to lobby, %d players", len(self.humans()))
        w = self.world
        w.shells, w.wrecks = [], []
        for t in w.tanks.values():
            if not t.retired:
                w.respawn(t, w.spawns[t.spawn_index])
        self._broadcast({"t": "lobby"})

    def _roster_json(self):
        return {str(k): v for k, v in self.roster.items()}

    def _peer(self, address):
        p = self.peers.get(address)
        if p is None:
            p = HostPeer(address, ReliableChannel(self.transport, address, self.clock),
                         self.clock())
            self.peers[address] = p
        return p

    def _broadcast(self, msg):
        for p in self.peers.values():
            if p.joined and not p.retired:
                p.channel.send(msg)

    def _welcome(self, peer):
        md = self.mapdata
        peer.channel.send({"t": "welcome", "tank_id": peer.tank_id, "token": peer.token,
                           "seed": md.seed, "size": md.size_name,
                           "reload_s": self.world.settings.reload_s, "tick": self.world.tick,
                           "round": self.round, "start_tick": self.freeze_until,
                           "state": self.state})
        peer.channel.send({"t": "roster", "roster": self._roster_json()})
        if self.rules is not None and hasattr(self.rules, "welcome"):
            self.rules.welcome(self, peer)

    # --- receiving -------------------------------------------------------------------------
    def _on_message(self, peer, msg):
        if msg.get("t") == "vehicle" and peer.joined:
            self._change_vehicle(peer, msg.get("vehicle"))
            return
        if msg.get("t") != "hello" or peer.joined:
            return
        if msg.get("version") != GAME_VERSION or msg.get("protocol") != PROTOCOL_VERSION:
            log.warning("rejected %s: version %s", peer.address, msg.get("version"))
            peer.channel.send({"t": "reject", "reason":
                               f"Version mismatch: host has {GAME_VERSION}, "
                               f"you have {msg.get('version')}"})
            return
        token = msg.get("token")
        old = next((p for p in self.peers.values()
                    if token and p.token == token and p is not peer and p.joined), None)
        if old is not None:                     # reconnect from a new address
            if old.retired:
                peer.channel.send({"t": "reject", "reason": "You left this match"})
                return
            del self.peers[old.address]
            peer.joined, peer.name, peer.token, peer.tank_id = True, old.name, token, old.tank_id
            self._welcome(peer)
            self._on_back(peer)                 # unpause / leave ghost mode
            return
        if self.state != "lobby" and self.rules is not None and \
                getattr(self.rules, "needs_lobby", False):
            peer.channel.send({"t": "reject", "reason": "Match in progress"})
            return
        if not self.free_spawns or len(self.humans()) >= self.max_humans:
            peer.channel.send({"t": "reject", "reason": "Game is full"})
            return
        color = self.free_colors.pop(0)
        vehicle = vehicles.valid(msg.get("vehicle"))
        tank = self.world.add_tank(color, False, self._take_spawn(), vehicle)
        peer.joined, peer.name, peer.tank_id = True, str(msg.get("name", "Player"))[:16], tank.id
        peer.token = token or uuid.uuid4().hex
        self.roster[tank.id] = {"name": peer.name, "color": color, "is_ai": False,
                                "vehicle": vehicle}
        self._welcome(peer)
        self.send_roster()
        log.info("%s joined from %s as %s", peer.name, peer.address, color)

    def _change_vehicle(self, peer, vehicle):
        """A player picks another tank in the lobby (ignored once the match runs)."""
        tank = self.world.tanks.get(peer.tank_id)
        if self.state != "lobby" or tank is None or vehicle not in vehicles.VEHICLES:
            return
        self.world.set_vehicle(tank, vehicle)
        self.roster[tank.id]["vehicle"] = vehicle
        self.send_roster()
        log.info("%s switched to %s", peer.name, vehicle)

    def _receive(self):
        now = self.clock()
        for address, data in self.transport.poll():
            if not data:
                continue
            kind = data[0]
            if kind == protocol.PING:            # echo at once: pure network round trip
                self.transport.send(address, bytes([protocol.PONG]) + data[1:])
                continue
            peer = self._peer(address)
            peer.last_recv = now
            if kind in (protocol.RELIABLE, protocol.ACK):
                for msg in peer.channel.on_packet(data):
                    self._on_message(peer, msg)
            elif kind == protocol.INPUT and peer.joined:
                for f in protocol.unpack_inputs(data):
                    if (peer.last_seq is None or f.tick > peer.last_seq) and \
                            f.tick not in peer.queue:
                        peer.queue[f.tick] = f

    def _next_input(self, peer):
        """One input per tick from the client's queue. A small adaptive buffer absorbs
        network jitter: if the queue runs dry, the buffer grows; after a calm spell it shrinks."""
        if not peer.queue or (peer.refilling and len(peer.queue) < peer.buffer):
            if not peer.queue and not peer.refilling and peer.last_seq is not None:
                peer.buffer = min(peer.buffer + 1, config.HOST_INPUT_BUFFER_MAX)
                peer.refilling = True
            peer.starved += 1
            peer.calm_ticks = 0
            return peer.last_input
        peer.refilling = False
        peer.calm_ticks += 1
        if peer.calm_ticks > 5 * config.TICK_RATE and peer.buffer > 1:
            peer.buffer -= 1
            peer.calm_ticks = 0
        seqs = sorted(peer.queue)
        fire = False
        # too far behind (a burst arrived after a stall): skip ahead, keeping any fire press
        while len(seqs) > peer.buffer + config.HOST_INPUT_BUFFER_MAX:
            skipped = peer.queue.pop(seqs.pop(0))   # pop first: `fire or pop()` would
            fire = fire or skipped.fire             # short-circuit and loop forever
            peer.skipped += 1
        seq = seqs[0]
        f = peer.queue.pop(seq)
        if fire and not f.fire:
            f = replace(f, fire=True)
        peer.last_seq = seq
        peer.last_input = f
        return f

    # --- connections -----------------------------------------------------------------------
    def _check_links(self):
        now = self.clock()
        for peer in list(self.peers.values()):
            if not peer.joined or peer.retired:
                continue
            silent = now - peer.last_recv
            if peer.connected and silent > config.LINK_TIMEOUT_S:
                peer.connected, peer.lost_at = False, now
                self._on_lost(peer)
            elif not peer.connected and silent < config.LINK_TIMEOUT_S:
                peer.connected = True
                self._on_back(peer)
            elif not peer.connected and now - peer.lost_at > config.RECONNECT_WINDOW_S:
                self._on_gone(peer)
        if self.paused and now > self.pause_deadline:
            self.paused = False
            self.state = "abandoned"
            self._broadcast({"t": "abandoned"})
            log.warning("match abandoned: connection not restored")

    def _in_play(self):
        """A match is being played (not lobby, not after the match ended)."""
        if self.state != "playing":
            return False
        return self.rules is None or getattr(self.rules, "state", "playing") in ("playing",
                                                                               "round_over")

    def _on_lost(self, peer):
        log.warning("lost %s %s (silent %.1f s), state=%s", peer.name, peer.address,
                    self.clock() - peer.last_recv, self.state)
        tank = self.world.tanks.get(peer.tank_id)
        peer.queue.clear()
        peer.last_input = NEUTRAL
        if not self._in_play():
            return                              # lobby / match over: removed if not back
        if len(self.humans()) <= 2:
            self.paused = True
            self.pause_deadline = self.clock() + config.RECONNECT_WINDOW_S
            self._broadcast({"t": "pause", "name": peer.name,
                             "seconds": config.RECONNECT_WINDOW_S})
        elif tank is not None:
            tank.ghost = True
            peer.unghost = False
            self._broadcast({"t": "ghost", "tank": tank.id, "name": peer.name,
                             "seconds": config.RECONNECT_WINDOW_S})

    def _on_back(self, peer):
        log.info("%s is back %s", peer.name, peer.address)
        tank = self.world.tanks.get(peer.tank_id)
        if self.paused and all(p.connected for p in self.humans()):
            self.paused = False
            self.freeze_until = self.world.tick + round(config.COUNTDOWN_S * config.TICK_RATE)
            self._broadcast({"t": "resume", "start_tick": self.freeze_until})
        if tank is not None and tank.ghost:
            peer.unghost = True

    def _remove(self, peer):
        tank = self.world.tanks.get(peer.tank_id)
        if tank is not None:
            del self.world.tanks[tank.id]
            self.free_spawns.append(tank.spawn_index)
            self.free_spawns.sort()
            self.free_colors.append(tank.color)
        self.roster.pop(peer.tank_id, None)
        self.peers.pop(peer.address, None)
        self.send_roster()

    def _on_gone(self, peer):
        tank = self.world.tanks.get(peer.tank_id)
        log.warning("%s did not reconnect within %.0f s", peer.name, config.RECONNECT_WINDOW_S)
        if not self._in_play():
            self._remove(peer)
            return
        if self.paused:
            return                              # the pause deadline abandons the match
        peer.retired = True
        peer.channel.unacked.clear()
        if tank is not None:
            tank.ghost, tank.alive, tank.retired = False, False, True
        self._broadcast({"t": "left", "tank": peer.tank_id, "name": peer.name})

    # --- tick ------------------------------------------------------------------------------
    def tick(self):
        self._receive()
        self._check_links()
        events = []
        if not self.paused and self.state != "abandoned":
            inputs = {}
            for peer in self.peers.values():
                if peer.joined and not peer.retired:
                    f = self._next_input(peer)
                    tank = self.world.tanks.get(peer.tank_id)
                    if tank is not None and tank.ghost:
                        f = NEUTRAL
                        if peer.unghost and not self.world.tank_overlaps(tank):
                            tank.ghost, peer.unghost = False, False
                            self._broadcast({"t": "unghost", "tank": tank.id})
                    inputs[peer.tank_id] = f
            for tank_id, fn in self.local_inputs.items():
                inputs[tank_id] = fn(self.world)
            if self.world.tick < self.freeze_until:
                inputs = {}                     # countdown / lobby: nobody moves yet
            events = self.world.step(inputs)
            if events:
                self._broadcast({"t": "events", "tick": self.world.tick, "events": events})
            if self.rules is not None:
                self.rules.on_events(self, events)
                self.rules.tick(self)
        self.frames += 1
        if self.frames % self.snapshot_every == 0:  # also a keep-alive while paused
            for peer in self.peers.values():
                if peer.joined and not peer.retired:
                    self.transport.send(peer.address, protocol.pack_snapshot(
                        self.world, peer.last_seq, self.round))
        for peer in self.peers.values():
            if peer.connected and not peer.retired:
                peer.channel.update()
        return events

    def stats(self):
        """One-line summary for the diagnostics log."""
        parts = [f"host tick {self.world.tick} state {self.state}"
                 f"{' PAUSED' if self.paused else ''}"]
        for p in self.peers.values():
            if not p.joined:
                continue
            parts.append(f"{p.name}: {'ok' if p.connected else 'LOST'}"
                         f"{' retired' if p.retired else ''} buf {p.buffer} "
                         f"starved {p.starved} skipped {p.skipped} "
                         f"unacked {len(p.channel.unacked)} resends {p.channel.resends}")
        return "; ".join(parts)
