"""Small / Medium / Large tanks (design doc D37): damage, hit points, sizes, speeds, reloads,
and that the vehicle type travels over the network and through settings."""
import math
import os
import tempfile
import unittest
from unittest import mock

import config
from game import highscores
from game.content import vehicles
from game.net import protocol
from game.net.localgame import LocalGame
from game.net.transport import NetSimConfig
from game.settings import GameSettings
from game.sim import scoring
from game.sim.inputs import InputFrame
from game.sim.world import Settings, World, Wreck

FIRE = InputFrame(0, 0, 0, True)


def duel_world(attacker, target, gap=30, reload_s=0.1):
    """Two tanks facing each other on an empty field; returns (world, a, b)."""
    spawns = [(10, 50, 0.0), (10 + gap, 50, math.pi), (50, 10, 0.0), (50, 90, 0.0)]
    w = World(100, [], spawns, Settings(reload_s))
    a = w.add_tank("red", False, 0, attacker)
    b = w.add_tank("blue", False, 1, target)
    return w, a, b


def hits_to_kill(attacker, target):
    w, a, b = duel_world(attacker, target)
    hits = 0
    for _ in range(60 * 30):
        for e in w.step({a.id: FIRE}):
            if e["type"] == "hit_tank":
                hits += 1
                if e["kill"]:
                    return hits
    return None


class VehicleStatTests(unittest.TestCase):
    def test_hits_to_kill_table(self):
        expected = {("small", "small"): 2, ("small", "mbt"): 3, ("small", "large"): 9,
                    ("mbt", "small"): 1, ("mbt", "mbt"): 1, ("mbt", "large"): 3,
                    ("large", "small"): 1, ("large", "mbt"): 1, ("large", "large"): 2,
                    ("small", "td"): 2, ("mbt", "td"): 1, ("large", "td"): 1,
                    ("td", "small"): 1, ("td", "mbt"): 1, ("td", "large"): 2}
        for (att, tgt), n in expected.items():
            self.assertEqual(hits_to_kill(att, tgt), n, f"{att} -> {tgt}")

    def test_damage_without_kill_reports_remaining_hp(self):
        w, a, b = duel_world("mbt", "large")
        for _ in range(120):
            ev = [e for e in w.step({a.id: FIRE}) if e["type"] == "hit_tank"]
            if ev:
                self.assertFalse(ev[0]["kill"])
                self.assertEqual(ev[0]["hp"], 200)
                self.assertEqual(ev[0]["damage"], 100)
                break
        self.assertTrue(b.alive)
        self.assertEqual(b.hp, 200)

    def test_relative_speed_size_and_reload(self):
        s, m, l = vehicles.SMALL, vehicles.MBT, vehicles.LARGE
        self.assertAlmostEqual(s.speed / m.speed, 1.75)
        self.assertAlmostEqual(l.speed / m.speed, 0.4)
        self.assertGreater(s.turn_rate, m.turn_rate)
        self.assertLess(l.turn_rate, m.turn_rate / 3)                # can't track a Small
        self.assertAlmostEqual(m.speed, 0.8 * 3.5 * m.length)      # 20% slower than before
        self.assertAlmostEqual(s.length / m.length, 30 / 40)
        self.assertAlmostEqual(l.length / m.length, 55 / 40)
        self.assertEqual(s.shell_speed, l.shell_speed)              # shells keep one speed
        w = World(100, [], [(10, 10, 0)] * 4, Settings(1.5))
        ticks = {v: w.reload_total_ticks(w.add_tank("red", False, 0, v))
                 for v in ("small", "mbt", "large")}
        self.assertEqual(ticks["mbt"], 90)
        self.assertAlmostEqual(ticks["small"], 90 * 0.4, delta=1)
        self.assertAlmostEqual(ticks["large"], 90 * 2.5, delta=1)

    def test_ai_hits_small_targets_less_often(self):
        from types import SimpleNamespace
        from game.ai.aim import hit_chance
        tgt = {v: SimpleNamespace(vtype=vehicles.get(v)) for v in ("small", "mbt", "large")}
        for level in (1, 5, 10):
            s, m, l = (hit_chance(level, tgt[v]) for v in ("small", "mbt", "large"))
            self.assertLess(s, m)
            self.assertLess(m, l)
            self.assertAlmostEqual(m, config.AI_ACCURACY[level])     # Medium = the table
        acc5 = config.AI_ACCURACY[5]
        self.assertAlmostEqual(hit_chance(5, tgt["small"]), 1 - (1 - acc5) ** 0.75)

    def test_faster_tanks_drive_further(self):
        drive = InputFrame(0, 1, 0, False)
        dist = {}
        for v in ("small", "mbt", "large"):
            w = World(400, [], [(20, 200, 0.0)] * 4, Settings(1.5))
            t = w.add_tank("red", False, 0, v)
            for _ in range(120):
                w.step({t.id: drive})
            dist[v] = t.x - 20
        self.assertGreater(dist["small"], dist["mbt"])
        self.assertGreater(dist["mbt"], dist["large"])

    def test_wreck_keeps_vehicle_size(self):
        w, a, b = duel_world("large", "large")
        for _ in range(60 * 10):
            w.step({a.id: FIRE})
            if not b.alive:
                break
        self.assertFalse(b.alive)
        wreck = w.wrecks[0]
        self.assertEqual(wreck.vehicle, "large")
        self.assertAlmostEqual(wreck.hl, vehicles.LARGE.length / 2)


class VehicleNetworkTests(unittest.TestCase):
    def test_snapshot_carries_vehicle_and_hp(self):
        w, a, b = duel_world("small", "large")
        b.hp = 166
        w.wrecks.append(Wreck(99, 7, "red", False, 5, 5, 0, 2.1, 1.05, 3, "small"))
        snap = protocol.unpack_snapshot(protocol.pack_snapshot(w, None))
        self.assertEqual(snap["tanks"][a.id]["vehicle"], "small")
        self.assertEqual(snap["tanks"][b.id]["vehicle"], "large")
        self.assertEqual(snap["tanks"][b.id]["hp"], 166)
        self.assertEqual(snap["wrecks"][99]["vehicle"], "small")

    def test_local_game_uses_chosen_vehicles(self):
        class Clock:
            t = 0.0

            def __call__(self):
                return self.t
        clock = Clock()
        g = LocalGame(4242, "medium", NetSimConfig(), clock, ai_levels=[1, 2],
                      vehicle="large", ai_vehicles=["small", "bogus"])
        for _ in range(120):
            clock.t += 1 / 60
            g.tick()
        host_tanks = g.host.world.tanks
        me = host_tanks[g.player.tank_id]
        self.assertEqual(me.vtype.id, "large")
        self.assertEqual(me.hp, 300)
        ai = sorted((g.host.roster[t.id]["level"], t.vtype.id)
                    for t in host_tanks.values() if t.is_ai)
        self.assertEqual(ai, [(1, "small"), (2, "mbt")])   # unknown id falls back to Medium
        # the client rebuilt every tank with the right type from snapshots
        for tid, t in host_tanks.items():
            self.assertEqual(g.player.world.tanks[tid].vtype.id, t.vtype.id)
        # single player: kill values include the AI type and the player's own type
        values = g.host.rules.kill_values(g.host)
        small_ai = next(t.id for t in host_tanks.values() if t.is_ai and t.vtype.id == "small")
        mbt_ai = next(t.id for t in host_tanks.values() if t.is_ai and t.vtype.id == "mbt")
        self.assertEqual(values[small_ai], scoring.kill_value(1, ai_count=2))
        self.assertEqual(values[mbt_ai], scoring.kill_value(2, ai_count=2))
        self.assertEqual(values[small_ai], 1150)   # 1000 x1.15 (2 AI); tank types are balanced


class VehicleSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"COMBAT_DATA_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_vehicle_lists_follow_ai_counts(self):
        s = GameSettings()
        s.sp_ai = [1, 2, 3]
        s.sp_ai_vehicles = ["large", "nope"]
        s.vehicle = "tank9000"
        s.clamp()
        self.assertEqual(s.sp_ai_vehicles, ["large", "mbt", "mbt"])
        self.assertEqual(s.vehicle, "mbt")
        s.sp_ai_vehicles = ["small", "small", "small", "small"]
        s.save()
        loaded = GameSettings.load()
        self.assertEqual(loaded.sp_ai_vehicles, ["small", "small", "small"])

    def test_high_score_text_names_tank_sizes(self):
        text = highscores.summary_text([1, 3], True, 1.5, "medium", "small", ["mbt", "large"])
        self.assertEqual(text, "S vs 2 AI L1M/L3L comms 1.5s medium")


if __name__ == "__main__":
    unittest.main()
