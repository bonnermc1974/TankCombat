"""AI and single-player rules tests (design doc §9, §10, §13)."""
import math
import unittest

from game.ai import levels
from game.ai.brain import AITeam, Brain
from game.ai.nav import NavGrid
from game.net.localgame import LocalGame
from game.net.transport import NetSimConfig
from game.sim import mapgen, scoring


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class LevelTests(unittest.TestCase):
    def test_speed_scaling_anchors(self):
        self.assertAlmostEqual(levels.params(1).mult, 0.375)       # D41: 25% easier
        self.assertAlmostEqual(levels.params(10).mult, 0.9375)
        mults = [levels.params(i).mult for i in range(1, 11)]
        self.assertEqual(mults, sorted(mults))

    def test_level_scales_reload(self):
        w = mapgen.make_world(mapgen.generate(1, "small"))
        player = w.add_tank("red", False, 0)
        for level, expect in ((1, 4.0), (10, 1.6)):
            t = w.add_tank("ai", True, 1)
            Brain(t.id, level, AITeam()).apply_level_to_tank(t)
            self.assertAlmostEqual(w.reload_total_ticks(t) / 60, expect, places=2)
        self.assertEqual(w.reload_total_ticks(player), 90)


class NavTests(unittest.TestCase):
    def test_path_between_all_spawns(self):
        for seed in range(1, 6):
            w = mapgen.make_world(mapgen.generate(seed, "medium"))
            nav = NavGrid(w)
            for a in w.spawns:
                for b in w.spawns:
                    if a is not b:
                        self.assertIsNotNone(nav.path(a[:2], b[:2]), (seed, a, b))

    def test_wreck_blocks_cells(self):
        w = mapgen.make_world(mapgen.generate(3, "medium"))
        nav = NavGrid(w)
        t = w.add_tank("ai", True, 0)
        x, y = w.spawns[0][:2]
        self.assertTrue(nav.free(*nav.cell_of(x + 20, y)))
        t.x, t.alive = x + 20, True
        w._destroy_tank(t, 0, [])
        nav.update_wrecks(w.wrecks)
        self.assertFalse(nav.free(*nav.cell_of(x + 20, y)))


class HuntTests(unittest.TestCase):
    def hunt(self, level, seed, limit_s=60):
        w = mapgen.make_world(mapgen.generate(seed, "medium"))
        me = w.add_tank("red", False, 0)
        ai = w.add_tank("ai", True, 1)
        b = Brain(ai.id, level, AITeam(), seed=seed)
        b.apply_level_to_tank(ai)
        for t in range(60 * limit_s):
            w.step({ai.id: b.get_input(w)})
            if not me.alive:
                return t / 60
        return None

    def test_level_10_finds_and_kills_a_parked_player(self):
        for seed in (1, 2, 3, 4):
            self.assertIsNotNone(self.hunt(10, seed), seed)

    def test_ai_tanks_move(self):
        w = mapgen.make_world(mapgen.generate(5, "medium"))
        w.add_tank("red", False, 0)
        ai = w.add_tank("ai", True, 1)
        b = Brain(ai.id, 1, AITeam(), seed=5)
        start = (ai.x, ai.y)
        for _ in range(60 * 5):
            w.step({ai.id: b.get_input(w)})
        self.assertGreater(math.hypot(ai.x - start[0], ai.y - start[1]), 10)


class ScoringTests(unittest.TestCase):
    def test_design_doc_examples(self):
        self.assertEqual(scoring.kill_value(1), 1000)
        self.assertEqual(scoring.kill_value(10), 10000)
        self.assertEqual(scoring.kill_value(10, comms=True, ai_count=3), 16250)
        self.assertLess(scoring.kill_value(5, reload_s=0.5), scoring.kill_value(5))
        self.assertGreater(scoring.kill_value(5, reload_s=3.0), scoring.kill_value(5))


class SinglePlayerRulesTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.g = LocalGame(4242, "medium", NetSimConfig(), self.clock, ai_level=1)
        self.run_ticks(60 * 4)          # join + countdown

    def run_ticks(self, n):
        for _ in range(n):
            self.clock.t += 1 / 60
            self.g.tick()
            for c in self.g.clients:
                c.view()

    def test_kill_scores_and_last_kill_starts_new_round_on_new_map(self):
        host, rules = self.g.host, self.g.host.rules
        self.assertEqual(rules.state, "playing")
        player = host.world.tanks[self.g.player.tank_id]
        seed_before = host.mapdata.seed
        ais = [t for t in host.world.tanks.values() if t.is_ai]
        events = []
        host.world._destroy_tank(ais[0], player.id, events)
        rules.on_events(host, events)
        self.assertEqual(rules.score, scoring.kill_value(1, ai_count=3))
        # AI-on-AI kill: no points
        events = []
        host.world._destroy_tank(ais[1], ais[2].id, events)
        rules.on_events(host, events)
        self.assertEqual(rules.kills, 1)
        events = []
        host.world._destroy_tank(ais[2], player.id, events)
        rules.on_events(host, events)
        self.run_ticks(60 * 4)
        self.assertEqual(rules.rounds_cleared, 1)
        self.assertNotEqual(host.mapdata.seed, seed_before)
        self.assertTrue(all(t.alive for t in host.world.tanks.values()))
        self.assertEqual(self.g.player.seed, host.mapdata.seed)     # client followed
        self.assertEqual(self.g.player.score["kills"], 2)

    def test_player_death_is_game_over(self):
        host = self.g.host
        player = host.world.tanks[self.g.player.tank_id]
        ai = next(t for t in host.world.tanks.values() if t.is_ai)
        events = []
        host.world._destroy_tank(player, ai.id, events)
        host.rules.on_events(host, events)
        self.run_ticks(10)
        self.assertEqual(host.rules.state, "over")
        self.assertIsNotNone(self.g.player.game_over)


if __name__ == "__main__":
    unittest.main()
