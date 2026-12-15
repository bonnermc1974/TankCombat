"""Progressive AI levels and the easier difficulty curve (design doc §9.2, D41, D42)."""
import unittest

import config
from game import highscores
from game.ai import levels
from game.net.localgame import LocalGame
from game.net.transport import NetSimConfig
from game.settings import GameSettings


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def run(g, clock, seconds):
    for _ in range(int(seconds * 60)):
        clock.t += 1 / 60
        g.tick()


def clear_round(g, clock):
    """Destroy every AI tank (no player credit), then wait out the round-clear pause."""
    w = g.host.world
    for t in list(w.tanks.values()):
        if t.is_ai and t.alive:
            w._destroy_tank(t, None, [])
    run(g, clock, config.ROUND_CLEAR_S + 0.5)


class DifficultyCurveTests(unittest.TestCase):
    def test_both_ends_are_25_percent_easier_and_smooth(self):
        acc = [config.AI_ACCURACY[lv] for lv in range(1, 11)]
        self.assertAlmostEqual(acc[0], 0.10 * 0.75)
        self.assertAlmostEqual(acc[-1], 0.99 * 0.75)
        steps = [b - a for a, b in zip(acc, acc[1:])]
        self.assertAlmostEqual(min(steps), max(steps))          # an even line
        self.assertAlmostEqual(levels.params(1).mult, 0.5 * 0.75)
        self.assertAlmostEqual(levels.params(10).mult, 1.25 * 0.75)
        self.assertAlmostEqual(levels.params(10).dodge, 0.95 * 0.75)
        self.assertGreater(levels.params(10).reaction_s, 0.12)  # slower to react than before


class ProgressiveTests(unittest.TestCase):
    def game(self, progressive, ai_levels=(4, 7)):
        clock = Clock()
        g = LocalGame(99, "small", NetSimConfig(), clock, ai_levels=list(ai_levels),
                      progressive=progressive)
        g.mode_index = 2                                         # idle: AI doesn't fight
        run(g, clock, 1.0)
        return g, clock

    def ai_levels(self, g):
        return sorted(r["level"] for r in g.host.roster.values() if r["is_ai"])

    def test_levels_start_at_1_and_rise_each_round(self):
        g, clock = self.game(True)
        self.assertEqual(self.ai_levels(g), [1, 1])
        for expect in (2, 3):
            clear_round(g, clock)
            self.assertEqual(self.ai_levels(g), [expect, expect])
            self.assertEqual(g.host.rules.state, "playing")
        # the tanks really got faster with their level, and kills are worth more
        ai = [t for t in g.host.world.tanks.values() if t.is_ai]
        self.assertAlmostEqual(ai[0].speed_mult, levels.params(3).mult)
        values = g.host.rules.kill_values(g.host)
        self.assertEqual(set(values.values()), {3450})             # 3000 x1.15 (2 AI)

    def test_levels_stop_at_10(self):
        g, clock = self.game(True, ai_levels=(1,))
        for _ in range(11):
            clear_round(g, clock)
        self.assertEqual(self.ai_levels(g), [10])

    def test_fixed_levels_stay_put(self):
        g, clock = self.game(False)
        clear_round(g, clock)
        self.assertEqual(self.ai_levels(g), [4, 7])

    def test_progressive_is_the_default_and_shows_in_high_scores(self):
        self.assertTrue(GameSettings().sp_progressive)
        text = highscores.summary_text([3, 3], False, 1.5, "medium", "mbt", ["td", "mbt"],
                                       progressive=True)
        self.assertIn("L3D/L3M prog", text)


if __name__ == "__main__":
    unittest.main()
