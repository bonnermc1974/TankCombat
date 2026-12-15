"""Step 6 tests: settings, high scores, battle stats, menus, gamepad mapping, sound, ping,
mixed AI levels."""
import math
import os
import tempfile
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from game import highscores  # noqa: E402
from game.client import ui  # noqa: E402
from game.client.gamepad import combine, frame_from  # noqa: E402
from game.net.localgame import LocalGame  # noqa: E402
from game.net.transport import NetSimConfig  # noqa: E402
from game.settings import GameSettings  # noqa: E402
from game.sim import mapgen  # noqa: E402
from game.sim.inputs import InputFrame  # noqa: E402
from game.sim.stats import BattleStats  # noqa: E402


class TempDataDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("COMBAT_DATA_DIR")
        os.environ["COMBAT_DATA_DIR"] = self.tmp.name

    def tearDown(self):
        if self.old is None:
            os.environ.pop("COMBAT_DATA_DIR", None)
        else:
            os.environ["COMBAT_DATA_DIR"] = self.old
        self.tmp.cleanup()


class SettingsTests(TempDataDir):
    def test_roundtrip_and_clamp(self):
        s = GameSettings.load()
        s.name, s.sp_ai, s.reload_s, s.master_volume = "Matt", [1, 3, 10, 7], 9.0, 150
        s.save()
        t = GameSettings.load()
        self.assertEqual(t.name, "Matt")
        self.assertEqual(t.sp_ai, [1, 3, 10])            # at most 3 AI tanks
        self.assertEqual(t.reload_s, 5.0)                # clamped to the allowed range
        self.assertEqual(t.master_volume, 100)

    def test_bad_file_gives_defaults(self):
        with open(GameSettings.path(), "w") as f:
            f.write("{not json")
        self.assertEqual(GameSettings.load().map_size, "medium")

    def test_seed_text(self):
        s = GameSettings()
        self.assertIsNone(s.seed())
        s.seed_text = "4242"
        self.assertEqual(s.seed(), 4242)


class HighScoreTests(TempDataDir):
    def test_ranking_and_top_ten(self):
        self.assertEqual(highscores.add("A", 5000, 2, 1, ""), 1)
        self.assertEqual(highscores.add("B", 9000, 3, 1, ""), 1)
        self.assertEqual(highscores.add("C", 100, 1, 0, ""), 3)
        for i in range(10):
            highscores.add(f"X{i}", 20000 + i, 5, 2, "")
        self.assertIsNone(highscores.add("Low", 50, 0, 0, ""))
        table = highscores.load()
        self.assertEqual(len(table), 10)
        self.assertEqual(table[0]["score"], 20009)


class StatsTests(unittest.TestCase):
    def test_accuracy_longest_hit_streak_nemesis(self):
        w = mapgen.make_world(mapgen.generate(1, "small"))
        a = w.add_tank("red", False, 0)
        b = w.add_tank("ai", True, 1)
        c = w.add_tank("ai", True, 2)
        st = BattleStats()
        st.track(a.id)
        ev = [{"type": "fire", "tank": a.id}, {"type": "fire", "tank": a.id},
              {"type": "hit_tank", "by": a.id, "tank": b.id, "dist": 28.0},
              {"type": "tank_destroyed", "tank": b.id, "by": a.id},
              {"type": "tank_destroyed", "tank": a.id, "by": c.id}]
        st.on_events(w, ev)
        s = st.summary(a.id, {b.id: "AI 1", c.id: "AI 2"}, 5.6)
        self.assertEqual((s["shots"], s["hits"], s["accuracy"]), (2, 1, 50))
        self.assertEqual(s["longest_hit"], 5.0)            # 28 blocks = 5 tank lengths
        self.assertEqual((s["kills_ai"], s["deaths"], s["best_streak"]), (1, 1, 1))
        self.assertEqual(s["nemesis"], "AI 2 x1")

    def test_hit_event_reports_distance(self):
        w = mapgen.make_world(mapgen.generate(1, "small"))
        a = w.add_tank("red", False, 0)
        b = w.add_tank("blue", False, 1)
        b.x, b.y = a.x + 30, a.y
        a.angle = 0.0
        w.wrecks.clear()
        w.buildings = []
        events = w.step({a.id: InputFrame(0, 0, 0, True)})
        for _ in range(60):
            events += w.step({})
        hit = next(e for e in events if e["type"] == "hit_tank")
        self.assertAlmostEqual(hit["dist"], 30.0, delta=0.5)


class MenuTests(unittest.TestCase):
    def test_navigation_and_widgets(self):
        state = {"n": 3, "c": "b", "t": ""}
        row_state = {"lvl": 3, "veh": "a"}
        row = ui.Row("AI 1", [
            ui.Number("Level", lambda: row_state["lvl"], lambda v: row_state.update(lvl=v), 1, 10),
            ui.Choice("Vehicle", [("a", "A"), ("b", "B")], lambda: row_state["veh"],
                      lambda v: row_state.update(veh=v)),
            ui.Label("Points", value_fn=lambda: "1,000")], (0.3, 0.5, 0.8))
        self.assertEqual(row.col, 0)
        row.on("right", None)
        self.assertEqual(row_state["lvl"], 4)               # left/right edit the focused cell
        row.on("select", None)
        self.assertEqual(row.col, 1)                        # Enter moves to the next column
        row.on("right", None)
        self.assertEqual(row_state["veh"], "b")
        row.on("select", None)
        self.assertEqual(row.col, 0)                        # the points label is skipped
        self.assertIn("next column", row.help)
        single = ui.Row("AI 2", [ui.Number("Level", lambda: 1, lambda v: None, 1, 10),
                                 ui.Choice("Vehicle", [("a", "A")], lambda: "a",
                                           lambda v: None)], (0.3, 0.5))
        self.assertIsNone(single.on("select", None))         # one-option vehicle isn't a stop
        self.assertNotIn("next column", single.help)

        m = ui.Menu("T", [
            ui.Label("info"),
            ui.Number("n", lambda: state["n"], lambda v: state.update(n=v), 1, 5),
            ui.Spacer(),
            ui.Choice("c", [("a", "A"), ("b", "B")], lambda: state["c"],
                      lambda v: state.update(c=v)),
            ui.TextField("t", lambda: state["t"], lambda v: state.update(t=v), 4, "0123456789"),
        ])
        self.assertIsInstance(m.current, ui.Number)        # labels are skipped
        for _ in range(5):
            m.handle("right")
        self.assertEqual(state["n"], 5)                     # clamped
        m.handle("down")
        self.assertIsInstance(m.current, ui.Choice)          # spacer skipped
        m.handle("right")
        self.assertEqual(state["c"], "a")                   # wraps around
        m.handle("down")
        for ch in "12x345":
            m.handle(("char", ch))
        self.assertEqual(state["t"], "1234")                # only digits, max 4
        m.handle("backspace")
        self.assertEqual(state["t"], "123")
        self.assertEqual(m.handle("back"), "back")


class FakePad:
    def __init__(self, **state):
        self.state = state

    def axis(self, name):
        return self.state.get(name, 0.0)

    def button(self, name):
        return self.state.get(name, False)


class GamepadTests(unittest.TestCase):
    def test_stick_drive_and_fire(self):
        s = GameSettings()
        f = frame_from(FakePad(ly=-0.9, lx=0.6, a=True), s)
        self.assertEqual((f.throttle, f.turn, f.fire), (1, 1, True))
        f = frame_from(FakePad(ly=0.1, lx=-0.1), s)           # inside the dead zone
        self.assertEqual((f.throttle, f.turn, f.fire), (0, 0, False))

    def test_trigger_drive_and_fire_buttons(self):
        s = GameSettings()
        s.gamepad_drive, s.gamepad_fire = "triggers", "RB"
        f = frame_from(FakePad(rt=1.0, rb=True), s)
        self.assertEqual((f.throttle, f.fire), (1, True))
        f = frame_from(FakePad(lt=1.0, down=False), s)
        self.assertEqual(f.throttle, -1)
        s.gamepad_fire = "RT"                                 # RT drives, so A fires
        self.assertTrue(frame_from(FakePad(a=True), s).fire)

    def test_keyboard_and_pad_combine(self):
        k = InputFrame(5, 1, 0, False)
        p = InputFrame(5, 1, -1, True)
        f = combine(k, p)
        self.assertEqual((f.throttle, f.turn, f.fire), (1, -1, True))
        self.assertEqual(combine(k, None), k)


class SoundTests(unittest.TestCase):
    def test_sounds_are_synthesized(self):
        from game.client.sound import Sounds
        pygame.mixer.pre_init(22050, -16, 2, 512)
        pygame.init()
        if not pygame.mixer.get_init():
            self.skipTest("no audio device")
        snd = Sounds(GameSettings())
        self.assertTrue(snd.ok)
        for name in ("fire", "boom", "thud", "crack", "beep", "horn", "click"):
            self.assertGreater(snd.fx[name].get_length(), 0.01)
        w = mapgen.make_world(mapgen.generate(1, "small"))
        t = w.add_tank("red", False, 0)
        t.speed = 10.0
        snd.update_engines(w, t.id)
        self.assertIn(t.id, snd.engines)
        snd.stop_all()
        self.assertEqual(snd.engines, {})


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class SessionTests(unittest.TestCase):
    def test_ping_and_mixed_ai_levels(self):
        clock = FakeClock()
        g = LocalGame(4242, "medium", NetSimConfig(latency_ms=20), clock, ai_levels=[1, 5],
                      reload_s=2.0)
        for _ in range(120):
            clock.t += 1 / 60
            g.tick()
        levels = sorted(r["level"] for r in g.host.roster.values() if r["is_ai"])
        self.assertEqual(levels, [1, 5])
        self.assertEqual(g.host.world.settings.reload_s, 2.0)
        self.assertIsNotNone(g.player.net_rtt)
        # 20 ms each way, plus up to a tick of polling delay on each side
        self.assertTrue(0.04 <= g.player.net_rtt <= 0.04 + 3 / 60, g.player.net_rtt)
        ai = [t for t in g.host.world.tanks.values() if t.is_ai]
        self.assertTrue(math.isclose(min(t.speed_mult for t in ai), 0.375))   # level 1 (D41)


if __name__ == "__main__":
    unittest.main()
