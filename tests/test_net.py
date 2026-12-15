"""Network layer tests (design doc §13): transports, reliability, protocol, and full
host + clients games under simulated bad networks, all in one process with a fake clock."""
import math
import random
import unittest
from unittest import mock

import config
from game.ai.aim import Aimer
from game.net import protocol
from game.net.client import ClientSession
from game.net.host import HostSession
from game.net.localgame import LocalGame
from game.net.reliable import ReliableChannel
from game.net.transport import (PRESETS, LocalHub, LocalTransport, NetSimConfig,
                                SimulatedTransport)
from game.sim import mapgen
from game.sim.inputs import InputFrame
from game.sim.world import Settings, World


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def preset(name):
    cfg = NetSimConfig()
    cfg.copy_from(next(p for p in PRESETS if p.name == name))
    return cfg


class TransportTests(unittest.TestCase):
    def test_local_delivery(self):
        hub = LocalHub()
        a, b = LocalTransport(hub, "a"), LocalTransport(hub, "b")
        a.send("b", b"hi")
        self.assertEqual(b.poll(), [("a", b"hi")])
        self.assertEqual(b.poll(), [])

    def test_simulated_latency_and_loss(self):
        hub, clock = LocalHub(), FakeClock()
        cfg = NetSimConfig(latency_ms=100, loss=0.25)
        a = SimulatedTransport(LocalTransport(hub, "a"), cfg, clock, seed=1)
        b = LocalTransport(hub, "b")
        for i in range(400):
            a.send("b", bytes([i % 256]))
        clock.t = 0.099
        a.flush()
        self.assertEqual(b.poll(), [])          # nothing before 100 ms
        clock.t = 0.101
        a.flush()
        got = len(b.poll())
        self.assertTrue(250 < got < 350, got)   # ~25% lost

    def test_netsim_parse(self):
        cfg = NetSimConfig.parse("latency=100,jitter=20,loss=5,dup=1,reorder=2")
        self.assertEqual((cfg.latency_ms, cfg.jitter_ms), (100, 20))
        self.assertAlmostEqual(cfg.loss, 0.05)


class ReliableTests(unittest.TestCase):
    def test_in_order_exactly_once_under_bad_network(self):
        hub, clock = LocalHub(), FakeClock()
        cfg = preset("bad")
        ta = SimulatedTransport(LocalTransport(hub, "a"), cfg, clock, seed=2)
        tb = SimulatedTransport(LocalTransport(hub, "b"), cfg, clock, seed=3)
        ca, cb = ReliableChannel(ta, "b", clock), ReliableChannel(tb, "a", clock)
        for i in range(200):
            ca.send({"n": i})
        got = []
        for _ in range(60 * 20):
            clock.t += 1 / 60
            for _, d in tb.poll():
                got += [m["n"] for m in cb.on_packet(d)]
            for _, d in ta.poll():
                ca.on_packet(d)
            ca.update()
            cb.update()
        self.assertEqual(got, list(range(200)))
        self.assertEqual(ca.unacked, {})


class ProtocolTests(unittest.TestCase):
    def test_snapshot_roundtrip(self):
        md = mapgen.generate(7, "small")
        w = mapgen.make_world(md)
        a = w.add_tank("red", False, 0)
        w.add_tank("ai", True, 1)
        w.step({a.id: InputFrame(0, 1, 1, True)})
        snap = protocol.unpack_snapshot(protocol.pack_snapshot(w, 41))
        self.assertEqual(snap["ack"], 41)
        self.assertEqual(snap["tick"], w.tick)
        self.assertAlmostEqual(snap["tanks"][a.id]["x"], a.x, places=4)
        self.assertEqual(len(snap["shells"]), 1)

    def test_inputs_roundtrip_keeps_last_ten(self):
        frames = [InputFrame(i, 1, -1, i % 2 == 0) for i in range(15)]
        self.assertEqual(protocol.unpack_inputs(protocol.pack_inputs(frames)), frames[-10:])


def random_driver(seed):
    rng = random.Random(seed)
    cur = [InputFrame()]

    def fn(client, seq):
        if seq % 30 == 0:
            cur[0] = InputFrame(seq, rng.choice((-1, 1, 1)), rng.choice((-1, 0, 1)),
                                rng.random() < 0.3)
        return cur[0]
    return fn


class EndToEndTests(unittest.TestCase):
    def run_game(self, preset_name, seconds=20):
        clock = FakeClock()
        g = LocalGame(4242, "medium", preset(preset_name), clock, remote_bots=True,
                      player_input=random_driver(1))
        pred, host = {}, {}
        for _ in range(60 * seconds):
            clock.t += 1 / 60
            g.tick()
            c = g.player
            if c.tank_id in (c.world.tanks if c.world else {}):
                t = c.world.tanks[c.tank_id]
                pred[c.seq] = (t.x, t.y)
                ht = g.host.world.tanks[c.tank_id]
                host[g.host.peers["player"].last_seq] = (ht.x, ht.y)
            for cl in g.clients:
                cl.view()
        return g, pred, host

    def test_everyone_connects_and_agrees_under_internet_conditions(self):
        g, pred, host = self.run_game("internet")
        self.assertEqual([c.state for c in g.clients], ["playing"] * 4)
        self.assertEqual(len(g.host.world.tanks), 4)
        # the player's spawn is the first one
        sx, sy, _ = g.host.world.spawns[0]
        self.assertEqual(g.player.tank_id, min(g.host.world.tanks))
        # prediction matches the host for the same input almost always
        errs = sorted(math.hypot(pred[s][0] - host[s][0], pred[s][1] - host[s][1])
                      for s in host if s in pred)
        self.assertGreater(len(errs), 1000)
        self.assertLess(errs[len(errs) // 2], 0.01)
        self.assertLess(errs[int(len(errs) * 0.95)], 0.5)
        # every client sees the same tanks (from its latest snapshot) as the host did
        for c in g.clients:
            self.assertEqual(set(c.world.tanks), set(g.host.world.tanks))

    def test_bad_network_still_converges(self):
        g, pred, host = self.run_game("bad")
        self.assertEqual([c.state for c in g.clients], ["playing"] * 4)
        errs = sorted(math.hypot(pred[s][0] - host[s][0], pred[s][1] - host[s][1])
                      for s in host if s in pred)
        self.assertLess(errs[len(errs) // 2], 0.2)

    def test_version_mismatch_is_rejected(self):
        hub, clock = LocalHub(), FakeClock()
        md = mapgen.generate(1, "small")
        host = HostSession(LocalTransport(hub, "host"), md, Settings(), clock)
        c = ClientSession(LocalTransport(hub, "c"), "host", "Old", clock)
        with mock.patch("game.net.client.GAME_VERSION", "0.0.1"):
            c.connect()
        for _ in range(10):
            clock.t += 1 / 60
            c.tick()
            host.tick()
        self.assertEqual(c.state, "rejected")
        self.assertIn("Version mismatch", c.reject_reason)
        self.assertEqual(len(host.world.tanks), 0)


class AimTests(unittest.TestCase):
    def hit_rate(self, level):
        w = World(1000, [], [(400, 500, 0.0), (480, 500, math.pi / 2)], Settings(1.5))
        me = w.add_tank("ai", True, 0)
        tg = w.add_tank("red", False, 1)
        aimer = Aimer(level, random.Random(level))
        shots = hits = 0
        for _ in range(60 * 240):
            if not tg.alive:
                w.wrecks.clear()
                tg.alive, tg.hp = True, 1
            traverse, fire = aimer.update(w, me, tg)           # turreted: aims with the turret
            ev = w.step({me.id: InputFrame(0, 0, 0, fire, traverse)})
            shots += sum(e["type"] == "fire" for e in ev)
            hits += sum(e["type"] == "tank_destroyed" for e in ev)
        return hits / shots

    def test_accuracy_follows_level(self):
        self.assertLess(self.hit_rate(1), 0.2)                # D41: 7.5% / 37% / 74%
        self.assertTrue(0.25 < self.hit_rate(5) < 0.5)
        self.assertTrue(0.62 < self.hit_rate(10) < 0.86)


if __name__ == "__main__":
    unittest.main()
