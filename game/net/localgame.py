"""Game sessions the app can run. All of them go through the real network code.

- LocalGame, single player (default): host and player inside one process over LocalTransport,
  AI tanks run by the host, single-player rules (rounds, score, game over).
- LocalGame, network test (remote_bots): the target tanks join as *virtual remote players*
  instead, each a full client with its own simulated network link. No rules: a sandbox.
- LanHost / LanClient (game.net.lan): real UDP on the LAN.
"""
import random

from game.ai import levels
from game.ai.brain import AITeam, Brain
from game.content import vehicles
from game.net.client import ClientSession
from game.net.host import HostSession
from game.net.rules import SinglePlayerRules
from game.net.transport import LocalHub, LocalTransport, NetSimConfig, SimulatedTransport
from game.sim import mapgen
from game.sim.world import Settings

MODES = ("hunt", "aim", "idle")


def bot_input(level, seed, everyone=True):
    """An input function that lets the AI drive a *client's* tank (virtual remote players,
    and --bot on a LAN client). It runs on that client's own view of the world."""
    team = AITeam()
    holder = {}

    def targets(world):
        me = holder.get("tank")
        return [t for t in world.tanks.values()
                if t.id != me and not t.ghost and (everyone or not t.is_ai)]

    def fn(client, seq):
        b = holder.get("brain")
        if b is None and client.tank_id is not None:
            holder["tank"] = client.tank_id
            b = holder["brain"] = Brain(client.tank_id, level, team, seed=seed,
                                        targets_fn=targets)
        if b is None or client.world is None:
            return None
        return b.get_input(client.world, "hunt")
    fn.holder = holder
    return fn


class GameSession:
    """What the app needs from any session, plus host-side AI management."""
    host = None
    player = None
    clients = ()
    remote_bots = False
    lan = False

    def _init_ai(self, ai_levels, comms, ai_vehicles=None):
        """ai_levels: one level (1-10) per AI tank, so levels can be mixed; ai_vehicles: one
        vehicle id per AI tank (default Medium)."""
        self.ai_levels = list(ai_levels)
        ai_vehicles = list(ai_vehicles or [])
        self.ai_vehicles = [vehicles.valid(ai_vehicles[i] if i < len(ai_vehicles) else None)
                            for i in range(len(self.ai_levels))]
        self.ai_level = max(self.ai_levels) if self.ai_levels else 1
        self.ai_count = len(self.ai_levels)
        self.mode_index = 0
        self.team = AITeam(comms=comms)
        self.brains = {}
        self._ai_added = False

    @property
    def mode(self):
        return MODES[self.mode_index]

    @property
    def comms(self):
        return self.team.comms

    def _add_host_ai(self):
        for i, level in enumerate(self.ai_levels, start=1):
            holder = {}

            def fn(world, holder=holder):
                return holder["brain"].get_input(world, self.mode)
            tank = self.host.add_ai(f"AI {i}", fn, level, self.ai_vehicles[i - 1])
            b = Brain(tank.id, level, self.team, seed=i * 7919)
            b.apply_level_to_tank(tank)
            holder["brain"] = self.brains[i] = b
        self._ai_added = True

    def set_ai_level(self, level):
        """Debug key F4: set every AI tank to one level."""
        self.ai_level = level
        self.ai_levels = [level] * len(self.ai_levels)
        if self.host is None:
            return
        for b in self.brains.values():
            b.set_level(level)
            t = self.host.world.tanks.get(b.tank_id)
            if t is not None and t.is_ai:
                b.apply_level_to_tank(t)
        for r in self.host.roster.values():
            if r["is_ai"]:
                r["level"] = level
        self.host.send_roster()
        if isinstance(self.host.rules, SinglePlayerRules):
            self.host.rules.send_score(self.host)

    def set_comms(self, on):
        self.team.comms = on
        if isinstance(getattr(self.host, "rules", None), SinglePlayerRules):
            self.host.rules.comms = on
            self.host.rules.send_score(self.host)

    def level_mult(self):
        return levels.params(self.ai_level).mult

    def close(self):
        pass


class LocalGame(GameSession):
    def __init__(self, seed, size_name, netcfg: NetSimConfig, clock, remote_bots=False,
                 ai_level=5, bot_count=3, player_input=None, comms=False, ai_levels=None,
                 reload_s=None, name="You", vehicle=vehicles.DEFAULT, ai_vehicles=None,
                 progressive=False):
        self.clock = clock
        self.netcfg = netcfg
        self.remote_bots = remote_bots
        if ai_levels is None:
            ai_levels = [ai_level] * bot_count
        progressive = progressive and not remote_bots
        if progressive:
            ai_levels = [1] * len(ai_levels)        # D42: round 1 is level 1
        self.bot_count = len(ai_levels)
        self._init_ai([] if remote_bots else ai_levels, comms, ai_vehicles)
        self.ai_level = max(ai_levels) if ai_levels else ai_level
        self.hub = LocalHub()
        self.mapdata = mapgen.generate(seed, size_name)
        rng = random.Random(seed)
        settings = Settings(reload_s) if reload_s else Settings()
        self.host = HostSession(self._link("host", rng), self.mapdata, settings, clock,
                                seed=seed)
        self.player = ClientSession(self._link("player", rng), "host", name, clock,
                                    player_input, vehicle)
        self.clients = [self.player]
        if remote_bots:
            for i in range(1, self.bot_count + 1):
                self.clients.append(ClientSession(self._link(f"bot{i}", rng), "host",
                                                  f"Remote {i}", clock,
                                                  self._remote_bot(i)))
        else:
            self.host.rules = SinglePlayerRules("player", comms, seed=seed,
                                                progressive=progressive)
            self.host.rules.on_new_round = lambda n: self.set_ai_level(min(10, n))

    def _remote_bot(self, index):
        """Virtual remote player: hunts only the real player."""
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

    def _link(self, address, rng):
        return SimulatedTransport(LocalTransport(self.hub, address), self.netcfg, self.clock,
                                  seed=rng.randrange(1 << 30))

    def set_ai_level(self, level):
        super().set_ai_level(level)
        if self.remote_bots:
            for b in self.brains.values():
                b.set_level(level)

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
