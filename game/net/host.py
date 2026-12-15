"""Host session: runs the authoritative simulation (design doc §4.1).

Clients send inputs every tick; the host applies them in order, one per tick, steps the world,
and sends snapshots (30 Hz) plus reliable events. AI tanks run here.
"""
from dataclasses import replace
import random

import config
from game.net import protocol
from game.net.reliable import ReliableChannel
from game.sim import mapgen
from game.sim.inputs import NEUTRAL
from game.version import GAME_VERSION, PROTOCOL_VERSION


class HostPeer:
    def __init__(self, address, channel):
        self.address = address
        self.channel = channel
        self.joined = False
        self.name = "?"
        self.tank_id = None
        self.queue = {}             # seq -> InputFrame, not yet applied
        self.last_seq = None        # last applied input seq
        self.last_input = NEUTRAL
        self.starved = 0            # ticks with no new input (input repeated)
        self.skipped = 0            # inputs dropped to catch up
        self.buffer = 1             # inputs to hold back against jitter (adapts)
        self.refilling = False
        self.calm_ticks = 0


class HostSession:
    def __init__(self, transport, mapdata, settings, clock, seed=None):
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
        self.freeze_until = 0       # host tick when the countdown ends
        self.rules = None           # game rules (single player), or None for a sandbox

    # --- players -------------------------------------------------------------------------
    def _take_spawn(self):
        return self.free_spawns.pop(0) if self.free_spawns else 0

    def add_ai(self, name, input_fn, level=None):
        tank = self.world.add_tank(config.AI_COLOR, True, self._take_spawn())
        self.local_inputs[tank.id] = input_fn
        self.roster[tank.id] = {"name": name, "color": config.AI_COLOR, "is_ai": True,
                                "level": level}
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
            t.x, t.y, t.angle = w.spawns[t.spawn_index]
            t.prev_x, t.prev_y, t.prev_angle = t.x, t.y, t.angle
            t.alive, t.hp, t.speed = True, t.vtype.hit_points, 0.0
            t.reload_ticks, t.shell_in_flight, t.turning = 0, False, 0
        self.round += 1
        self.freeze_until = w.tick + round(config.COUNTDOWN_S * config.TICK_RATE)
        self._broadcast({"t": "round", "round": self.round, "seed": self.mapdata.seed,
                         "start_tick": self.freeze_until})

    def _roster_json(self):
        return {str(k): v for k, v in self.roster.items()}

    def _peer(self, address):
        p = self.peers.get(address)
        if p is None:
            p = HostPeer(address, ReliableChannel(self.transport, address, self.clock))
            self.peers[address] = p
        return p

    def _broadcast(self, msg):
        for p in self.peers.values():
            if p.joined:
                p.channel.send(msg)

    # --- receiving -----------------------------------------------------------------------
    def _on_message(self, peer, msg):
        if msg.get("t") != "hello" or peer.joined:
            return
        if msg.get("version") != GAME_VERSION or msg.get("protocol") != PROTOCOL_VERSION:
            peer.channel.send({"t": "reject", "reason":
                               f"Version mismatch: host has {GAME_VERSION}, "
                               f"you have {msg.get('version')}"})
            return
        if not self.free_spawns:
            peer.channel.send({"t": "reject", "reason": "Game is full"})
            return
        color = self.free_colors.pop(0)
        tank = self.world.add_tank(color, False, self._take_spawn())
        peer.joined, peer.name, peer.tank_id = True, str(msg.get("name", "Player"))[:16], tank.id
        self.roster[tank.id] = {"name": peer.name, "color": color, "is_ai": False}
        md = self.mapdata
        peer.channel.send({"t": "welcome", "tank_id": tank.id, "seed": md.seed,
                           "size": md.size_name, "reload_s": self.world.settings.reload_s,
                           "tick": self.world.tick, "round": self.round,
                           "start_tick": self.freeze_until})
        self._broadcast({"t": "roster", "roster": self._roster_json()})

    def _receive(self):
        for address, data in self.transport.poll():
            if not data:
                continue
            kind = data[0]
            peer = self._peer(address)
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
            fire = fire or peer.queue.pop(seqs.pop(0)).fire
            peer.skipped += 1
        seq = seqs[0]
        f = peer.queue.pop(seq)
        if fire and not f.fire:
            f = replace(f, fire=True)
        peer.last_seq = seq
        peer.last_input = f
        return f

    # --- tick ----------------------------------------------------------------------------
    def tick(self):
        self._receive()
        inputs = {}
        for peer in self.peers.values():
            if peer.joined:
                inputs[peer.tank_id] = self._next_input(peer)
        for tank_id, fn in self.local_inputs.items():
            inputs[tank_id] = fn(self.world)
        if self.world.tick < self.freeze_until:
            inputs = {}                     # countdown: nobody moves yet
        events = self.world.step(inputs)
        if events:
            self._broadcast({"t": "events", "tick": self.world.tick, "events": events})
        if self.rules is not None:
            self.rules.on_events(self, events)
            self.rules.tick(self)
        if self.world.tick % self.snapshot_every == 0:
            for peer in self.peers.values():
                if peer.joined:
                    self.transport.send(peer.address, protocol.pack_snapshot(
                        self.world, peer.last_seq, self.round))
        for peer in self.peers.values():
            peer.channel.update()
        return events
