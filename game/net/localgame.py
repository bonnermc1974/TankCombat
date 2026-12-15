"""Runs a host and its clients inside one process over LocalTransport, each link wrapped in the
network simulator.

- Single player (default): the player against AI tanks run by the host, with the single-player
  rules (rounds, score, game over).
- Network test (remote_bots): the target tanks join as *virtual remote players* instead: each
  is a full client with its own simulated network link, exactly like a second computer would
  be. No rules: a sandbox for testing the network code on one PC.
"""
import random

from game.ai.brain import AITeam, Brain
from game.ai import levels
from game.net.client import ClientSession
from game.net.host import HostSession
from game.net.rules import SinglePlayerRules
from game.net.transport import LocalHub, LocalTransport, NetSimConfig, SimulatedTransport
from game.sim import mapgen
from game.sim.world import Settings

MODES = ("hunt", "aim", "idle")


class LocalGame:
    def __init__(self, seed, size_name, netcfg: NetSimConfig, clock, remote_bots=False,
                 ai_level=5, bot_count=3, player_input=None, comms=False):
        self.clock = clock
        self.netcfg = netcfg
        self.remote_bots = remote_bots
        self.ai_level = ai_level
        self.mode_index = 0
        self.hub = LocalHub()
        self.mapdata = mapgen.generate(seed, size_name)
        rng = random.Random(seed)
        self.host = HostSession(self._link("host", rng), self.mapdata, Settings(), clock,
                                seed=seed)
        self.player = ClientSession(self._link("player", rng), "host", "You", clock,
                                    player_input)
        self.clients = [self.player]
        self.team = AITeam(comms=comms)
        self.brains = {}
        self.bot_count = bot_count
        self._ai_added = False
        if remote_bots:
            for i in range(1, bot_count + 1):
                self.clients.append(ClientSession(self._link(f"bot{i}", rng), "host",
                                                  f"Remote {i}", clock, self._bot_input(i)))
        else:
            self.host.rules = SinglePlayerRules("player", comms, seed=seed)

    def _link(self, address, rng):
        return SimulatedTransport(LocalTransport(self.hub, address), self.netcfg, self.clock,
                                  seed=rng.randrange(1 << 30))

    # --- AI ------------------------------------------------------------------------------
    @property
    def mode(self):
        return MODES[self.mode_index]

    @property
    def comms(self):
        return self.team.comms

    def _bot_input(self, index):
        """A virtual remote player: the AI brain running on that client's own view."""
        team = AITeam()

        def fn(client, seq):
            b = self.brains.get(index)
            if b is None and client.tank_id is not None:
                pid = self.player.tank_id
                b = self.brains[index] = Brain(
                    client.tank_id, self.ai_level, team, seed=index,
                    targets_fn=lambda w: [t for t in w.tanks.values() if t.id == pid])
            if b is None:
                return None
            return b.get_input(client.world, self.mode)
        return fn

    def _add_host_ai(self):
        for i in range(1, self.bot_count + 1):
            holder = {}

            def fn(world, holder=holder):
                return holder["brain"].get_input(world, self.mode)
            tank = self.host.add_ai(f"AI {i}", fn, self.ai_level)
            b = Brain(tank.id, self.ai_level, self.team, seed=i * 7919)
            b.apply_level_to_tank(tank)
            holder["brain"] = self.brains[i] = b
        self._ai_added = True

    def set_ai_level(self, level):
        self.ai_level = level
        for b in self.brains.values():
            b.set_level(level)
            t = self.host.world.tanks.get(b.tank_id)
            if t is not None and t.is_ai:
                b.apply_level_to_tank(t)
        for tid, r in self.host.roster.items():
            if r["is_ai"]:
                r["level"] = level
        self.host.send_roster()
        if self.host.rules:
            self.host.rules.send_score(self.host)

    def set_comms(self, on):
        self.team.comms = on
        if self.host.rules:
            self.host.rules.comms = on
            self.host.rules.send_score(self.host)

    def level_mult(self):
        return levels.params(self.ai_level).mult

    # --- tick ----------------------------------------------------------------------------
    def tick(self):
        self.player.connect()
        for c in self.clients:
            c.tick()
        self.host.tick()
        # bots join after the player, so the player always gets the first spawn
        if self.player.state == "playing":
            if not self.remote_bots and not self._ai_added:
                self._add_host_ai()
            for c in self.clients[1:]:
                c.connect()
