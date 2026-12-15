"""LAN sessions over real UDP (design doc §4).

LanHost: the host's game socket (port 41971, or the next free one), the discovery responder
(port 41970), AI tanks, the multiplayer rules, and the host player's own client, which talks
to the host over UDP on localhost like any other client.

LanClient: a joining player. With a bot input function the AI drives this player (handy for
testing with one person and two computers).
"""
import random
import socket

import config
from game.content import vehicles
from game.net.client import ClientSession
from game.net.discovery import DiscoveryServer
from game.net.host import HostSession
from game.net.localgame import GameSession
from game.net.mprules import MultiplayerRules
from game.net.transport import SimulatedTransport
from game.net.udp import UdpTransport, bind_game_port
from game.sim import mapgen
from game.sim.world import Settings
from game import storage


def default_name():
    try:
        import getpass
        return getpass.getuser()[:16] or "Player"
    except Exception:
        return socket.gethostname()[:16] or "Player"


class LanHost(GameSession):
    lan = True

    def __init__(self, name, seed, size_name, netcfg, clock, player_input=None, ai_count=0,
                 ai_level=3, comms=False, rounds_to_win=config.DEFAULT_ROUNDS_TO_WIN,
                 reload_s=config.DEFAULT_RELOAD_S, port=config.GAME_PORT,
                 discovery_port=config.DISCOVERY_PORT, save_results=True, ai_levels=None,
                 vehicle=vehicles.DEFAULT, ai_vehicles=None):
        self.clock = clock
        self.netcfg = netcfg
        if ai_levels is None:
            ai_levels = [ai_level] * ai_count
        ai_levels = list(ai_levels)[:2]         # at least 2 humans, at most 4 tanks
        ai_count = len(ai_levels)
        self._init_ai(ai_levels, comms, ai_vehicles)
        rng = random.Random(seed)
        self.udp = bind_game_port(port)
        self.port = self.udp.port
        self.mapdata = mapgen.generate(seed, size_name)
        transport = SimulatedTransport(self.udp, netcfg, clock, seed=rng.randrange(1 << 30))
        transport.port = self.port
        self.host = HostSession(transport, self.mapdata, Settings(reload_s), clock, seed=seed,
                                lobby=True, max_humans=4 - ai_count)
        save = (lambda r: storage.append_json_list("battles.json", r)) if save_results else None
        self.host.rules = MultiplayerRules(rounds_to_win, seed=seed, save_fn=save)
        self.discovery = DiscoveryServer(self._beacon, clock, discovery_port)
        self.host_name = name
        self.cudp = UdpTransport(("127.0.0.1", 0))
        self.player = ClientSession(SimulatedTransport(self.cudp, netcfg, clock,
                                                       seed=rng.randrange(1 << 30)),
                                    ("127.0.0.1", self.port), name, clock, player_input,
                                    vehicle)
        self.clients = [self.player]

    def _beacon(self):
        info = self.host.info()
        info["host_name"] = self.host_name
        info["port"] = self.port
        return info

    @property
    def rules(self):
        return self.host.rules

    def can_start(self):
        return self.rules.can_start(self.host)

    def start(self):
        return self.rules.start_match(self.host)

    def back_to_lobby(self):
        self.rules.back_to_lobby(self.host)

    def tick(self):
        self.player.connect()
        self.player.tick()
        self.host.tick()
        self.discovery.poll()
        if self.player.state == "playing" and not self._ai_added:
            self._add_host_ai()

    def close(self):
        self.discovery.close()
        self.udp.close()
        self.cudp.close()


class LanClient(GameSession):
    lan = True

    def __init__(self, address, name, netcfg, clock, player_input=None,
                 vehicle=vehicles.DEFAULT):
        self.clock = clock
        self.netcfg = netcfg
        self._init_ai([], False)
        self.address = address
        self.udp = UdpTransport(("0.0.0.0", 0))
        self.player = ClientSession(SimulatedTransport(self.udp, netcfg, clock), address, name,
                                    clock, player_input, vehicle)
        self.clients = [self.player]

    def tick(self):
        self.player.connect()
        self.player.tick()

    def close(self):
        self.udp.close()
