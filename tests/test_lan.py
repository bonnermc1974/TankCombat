"""LAN play tests (design doc §4.4, §4.7, §5.7): disconnects, ghosts, reconnects, multiplayer
rules, and real UDP + discovery on localhost."""
import time
import unittest

import config
from game.net.client import ClientSession
from game.net.discovery import DiscoveryClient, DiscoveryServer
from game.net.host import HostSession
from game.net.mprules import MultiplayerRules
from game.net.transport import LocalHub, LocalTransport
from game.net.udp import UdpTransport
from game.sim import mapgen
from game.sim.inputs import InputFrame
from game.sim.world import Settings


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Match:
    """A host with MultiplayerRules and n clients over LocalTransport, on a fake clock.
    Clients in `self.offline` aren't ticked: to the host they've gone silent."""

    def __init__(self, n, ai=0, rounds=2):
        self.clock = FakeClock()
        self.hub = LocalHub()
        md = mapgen.generate(1234, "medium")
        self.host = HostSession(LocalTransport(self.hub, "host"), md, Settings(), self.clock,
                                seed=1, lobby=True, max_humans=4 - ai)
        self.host.rules = MultiplayerRules(rounds, seed=1)
        self.clients = []
        for i in range(n):
            c = ClientSession(LocalTransport(self.hub, f"c{i}"), "host", f"P{i}", self.clock)
            c.connect()
            self.clients.append(c)
        for i in range(ai):
            self.host.add_ai(f"AI {i}", lambda w: InputFrame(w.tick), 1)
        self.offline = set()
        self.run(0.5)

    def run(self, seconds):
        for _ in range(int(seconds * 60)):
            self.clock.t += 1 / 60
            for i, c in enumerate(self.clients):
                if i not in self.offline:
                    c.tick()
                    c.view()
            self.host.tick()

    def start(self):
        ok = self.host.rules.start_match(self.host)
        self.run(config.COUNTDOWN_S + 0.5)
        return ok

    def tank(self, i):
        return self.host.world.tanks[self.clients[i].tank_id]


class LobbyTests(unittest.TestCase):
    def test_lobby_needs_two_players_and_rejects_late_joiners(self):
        m = Match(1)
        self.assertFalse(m.host.rules.can_start(m.host))
        late = ClientSession(LocalTransport(m.hub, "c1"), "host", "P1", m.clock)
        late.connect()
        m.clients.append(late)
        m.run(0.5)
        self.assertTrue(m.start())
        self.assertEqual(late.match, "playing")
        third = ClientSession(LocalTransport(m.hub, "late"), "host", "Late", m.clock)
        third.connect()
        m.clients.append(third)
        m.run(0.5)
        self.assertEqual(third.state, "rejected")
        self.assertIn("in progress", third.reject_reason)

    def test_players_choose_their_tank_in_the_lobby(self):
        m = Match(2)
        c = m.clients[1]
        c.change_vehicle("td")
        c.change_vehicle("bogus")                       # unknown ids are ignored
        m.run(0.5)
        tank = m.host.world.tanks[c.tank_id]
        self.assertEqual(tank.vtype.id, "td")
        self.assertEqual(tank.hp, 68)
        self.assertEqual(m.host.roster[c.tank_id]["vehicle"], "td")
        # every client sees the choice: in the roster and in its copy of the world
        for other in m.clients:
            self.assertEqual(other.roster[c.tank_id]["vehicle"], "td")
            self.assertEqual(other.world.tanks[c.tank_id].vtype.id, "td")
        # once the match runs, the choice is locked
        self.assertTrue(m.start())
        c.change_vehicle("large")
        m.run(0.5)
        self.assertEqual(m.host.world.tanks[c.tank_id].vtype.id, "td")

    def test_leaving_the_lobby_frees_the_slot(self):
        m = Match(3)
        m.offline.add(2)
        m.run(config.LINK_TIMEOUT_S + config.RECONNECT_WINDOW_S + 1)
        self.assertEqual(len(m.host.humans()), 2)
        self.assertEqual(len(m.host.world.tanks), 2)


class DisconnectTests(unittest.TestCase):
    def test_two_players_pause_and_resume(self):
        m = Match(2)
        m.start()
        m.offline.add(1)
        m.run(config.LINK_TIMEOUT_S + 1)
        self.assertTrue(m.host.paused)
        self.assertIsNotNone(m.clients[0].paused)
        tick = m.host.world.tick
        m.run(3)
        self.assertEqual(m.host.world.tick, tick)          # the world is frozen
        m.offline.clear()
        m.run(1)
        self.assertFalse(m.host.paused)
        self.assertIsNone(m.clients[0].paused)
        self.assertGreater(m.clients[0].countdown(), 0)    # 3-2-1 before play resumes
        m.run(config.COUNTDOWN_S + 1)
        self.assertGreater(m.host.world.tick, tick)

    def test_two_players_abandoned_after_30s(self):
        m = Match(2)
        m.start()
        m.offline.add(1)
        m.run(config.LINK_TIMEOUT_S + config.RECONNECT_WINDOW_S + 1)
        self.assertEqual(m.host.state, "abandoned")
        self.assertEqual(m.clients[0].match, "abandoned")

    def test_leaving_after_the_match_is_not_an_abandon(self):
        m = Match(2, rounds=1)
        m.start()
        w, rules = m.host.world, m.host.rules
        events = []
        w._destroy_tank(m.tank(1), m.tank(0).id, events)
        rules.on_events(m.host, events)
        m.run(config.ROUND_CLEAR_S + 1)
        self.assertEqual(rules.state, "over")
        m.offline.add(1)
        m.run(config.LINK_TIMEOUT_S + config.RECONNECT_WINDOW_S + 1)
        self.assertFalse(m.host.paused)
        self.assertNotEqual(m.host.state, "abandoned")
        self.assertEqual(len(m.host.humans()), 1)       # the leaver's slot is free again

    def test_three_players_ghost_then_back(self):
        m = Match(3)
        m.start()
        m.offline.add(2)
        m.run(config.LINK_TIMEOUT_S + 1)
        self.assertFalse(m.host.paused)
        ghost = m.tank(2)
        self.assertTrue(ghost.ghost)
        self.assertIn(ghost.id, m.clients[0].ghosts)
        # a ghost can't be hit: a shell passes through it
        w = m.host.world
        shooter = m.tank(0)
        shooter.x, shooter.y, shooter.angle = ghost.x - 15, ghost.y, 0.0
        w.shells.clear()
        shooter.reload_ticks, shooter.shell_in_flight = 0, False
        events = w.step({shooter.id: InputFrame(0, 0, 0, True)})
        for _ in range(30):
            events += w.step({})
        self.assertFalse(any(e["type"] == "hit_tank" for e in events))
        self.assertTrue(ghost.alive)
        m.offline.clear()
        m.run(1)
        self.assertFalse(ghost.ghost)
        self.assertNotIn(ghost.id, m.clients[0].ghosts)

    def test_ghost_does_not_keep_the_round_going(self):
        m = Match(3)
        m.start()
        m.offline.add(2)
        m.run(config.LINK_TIMEOUT_S + 1)
        w, rules = m.host.world, m.host.rules
        events = []
        w._destroy_tank(m.tank(1), m.tank(0).id, events)
        rules.on_events(m.host, events)
        m.run(0.2)
        self.assertEqual(rules.state, "round_over")
        self.assertEqual(rules.stats.stat(m.tank(0).id)["wins"], 1)

    def test_three_players_ghost_retired_after_30s(self):
        m = Match(3)
        m.start()
        m.offline.add(2)
        m.run(config.LINK_TIMEOUT_S + config.RECONNECT_WINDOW_S + 1)
        t = m.tank(2)
        self.assertTrue(t.retired)
        self.assertFalse(t.alive)
        self.assertIn(t.id, m.clients[0].left)

    def test_reconnect_from_new_address_with_token(self):
        m = Match(3)
        m.start()
        old = m.clients[2]
        m.offline.add(2)
        m.run(config.LINK_TIMEOUT_S + 1)
        again = ClientSession(LocalTransport(m.hub, "c2-new"), "host", "P2", m.clock)
        again.token = old.token
        again.connect()
        m.clients[2] = again
        m.offline.clear()
        m.run(1.5)
        self.assertEqual(again.state, "playing")
        self.assertEqual(again.tank_id, old.tank_id)
        self.assertFalse(m.host.world.tanks[old.tank_id].ghost)

    def test_client_notices_host_silence(self):
        m = Match(2)
        m.start()
        m.host.tick = lambda: None                   # the host machine "dies"
        m.run(config.LINK_TIMEOUT_S + 1)
        self.assertIsNotNone(m.clients[0].link_lost_for())
        self.assertTrue(m.clients[0].frozen())


class InputQueueTests(unittest.TestCase):
    def test_catching_up_over_skipped_fire_presses_terminates(self):
        """Regression: a burst of late inputs where a skipped one held fire froze the host
        (`fire or queue.pop()` short-circuited, so the loop never shrank the queue)."""
        from game.net.host import HostPeer
        m = Match(1)
        peer = HostPeer("x", None, 0.0)
        for seq in range(1, 200):
            peer.queue[seq] = InputFrame(seq, 1, 0, seq % 3 == 0)
        f = m.host._next_input(peer)
        self.assertTrue(f.fire)                     # the skipped fire press is kept
        self.assertLessEqual(len(peer.queue), peer.buffer + config.HOST_INPUT_BUFFER_MAX)
        self.assertGreater(peer.skipped, 0)


class MultiplayerRulesTests(unittest.TestCase):
    def test_last_human_standing_wins_rounds_and_match(self):
        m = Match(2, rounds=2)
        m.start()
        rules = m.host.rules
        seeds = {m.host.mapdata.seed}
        for _ in range(2):
            w = m.host.world
            loser, winner = m.tank(1), m.tank(0)
            events = []
            w._destroy_tank(loser, winner.id, events)
            rules.on_events(m.host, events)
            m.run(config.ROUND_CLEAR_S + config.COUNTDOWN_S + 1)
            seeds.add(m.host.mapdata.seed)
        self.assertEqual(rules.state, "over")
        self.assertEqual(rules.results["winner"], "P0")
        self.assertEqual(m.clients[1].results["winner"], "P0")
        row = next(r for r in rules.results["rows"] if r["name"] == "P0")
        self.assertEqual((row["wins"], row["kills_human"]), (2, 2))
        self.assertGreaterEqual(len(seeds), 2)       # new map each round

    def test_ai_respawns_only_where_no_human_can_see(self):
        m = Match(2, ai=1)
        m.start()
        rules = m.host.rules
        ai = next(t for t in m.host.world.tanks.values() if t.is_ai)
        events = []
        m.host.world._destroy_tank(ai, m.tank(0).id, events)
        rules.on_events(m.host, events)
        self.assertIn(ai.id, rules.respawn_at)
        m.run(config.AI_RESPAWN_S[1] + 2)
        self.assertTrue(ai.alive)
        # everyone stands still (neutral inputs), so what holds now held at the respawn
        for i in (0, 1):
            h = m.tank(i)
            self.assertFalse(m.host.world.line_clear(h.x, h.y, ai.x, ai.y))


class UdpTests(unittest.TestCase):
    def test_udp_loopback(self):
        a, b = UdpTransport(("127.0.0.1", 0)), UdpTransport(("127.0.0.1", 0))
        try:
            a.send(b.address, b"ping")
            got = []
            for _ in range(50):
                got = b.poll()
                if got:
                    break
                time.sleep(0.01)
            self.assertEqual(got[0][1], b"ping")
            self.assertEqual(got[0][0][1], a.port)
        finally:
            a.close()
            b.close()

    def test_discovery_on_localhost(self):
        port = 47870
        server = DiscoveryServer(lambda: {"game": "Combat", "id": "x1", "port": 47871,
                                          "host_name": "T", "version": "v"},
                                 time.perf_counter, port)
        client = DiscoveryClient(time.perf_counter, port)
        try:
            found = []
            for _ in range(100):
                server.poll()
                client.poll()
                found = client.games()
                if found:
                    break
                time.sleep(0.02)
            self.assertTrue(found)
            self.assertEqual(found[0][1]["host_name"], "T")
            self.assertEqual(found[0][0][1], 47871)
        finally:
            server.close()
            client.close()


if __name__ == "__main__":
    unittest.main()
