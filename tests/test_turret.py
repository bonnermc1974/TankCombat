"""Independent turrets and the tank destroyer (design doc §6.2, §6.5, D39, D40)."""
import math
import unittest
from unittest import mock

from game.ai.brain import AITeam, Brain
from game.client import gamepad
from game.content import vehicles
from game.net import protocol
from game.net.localgame import MODES, LocalGame
from game.net.transport import NetSimConfig
from game.settings import GameSettings
from game.sim.inputs import InputFrame
from game.sim.world import Settings, World, Wreck

LEFT, RIGHT = -1, 1


def field(vehicle="mbt", size=200):
    w = World(size, [], [(size / 2, size / 2, 0.0), (20, 20, 0.0), (180, 20, 0.0),
                         (20, 180, 0.0)], Settings(0.5))
    return w, w.add_tank("red", False, 0, vehicle)


def traverse(direction, turn=0, fire=False):
    return InputFrame(0, 0, turn, fire, direction)


class TurretInputTests(unittest.TestCase):
    def test_traverse_survives_packing(self):
        for t in (-1, 0, 1):
            f = InputFrame(7, 1, -1, True, t)
            self.assertEqual(InputFrame.unpack(f.pack()), f)
        self.assertEqual(InputFrame(3).traverse, 0)

    def test_keyboard_wasd_drives_and_arrows_turn_the_turret(self):
        import pygame
        from game.client.input import KeyboardInput
        held = {pygame.K_w, pygame.K_a, pygame.K_RIGHT, pygame.K_SPACE, pygame.K_UP}

        class Keys:
            def __getitem__(self, k):
                return k in held
        with mock.patch("pygame.key.get_pressed", return_value=Keys()):
            f = KeyboardInput().sample(9)
        self.assertEqual((f.throttle, f.turn, f.traverse, f.fire), (1, -1, 1, True))
        held = {pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT}           # Up/Down do nothing
        with mock.patch("pygame.key.get_pressed", return_value=Keys()):
            f = KeyboardInput().sample(9)
        self.assertEqual((f.throttle, f.turn, f.traverse), (0, 0, -1))

    def test_gamepad_right_stick_and_dpad_turn_the_turret(self):
        class Pad:
            def __init__(self, **s):
                self.s = s

            def axis(self, n):
                return self.s.get(n, 0.0)

            def button(self, n):
                return self.s.get(n, False)
        s = GameSettings()
        f = gamepad.frame_from(Pad(lx=0.9, rx=-0.9), s)
        self.assertEqual((f.turn, f.traverse), (1, -1))
        f = gamepad.frame_from(Pad(right=True), s)              # D-pad: turret, not hull
        self.assertEqual((f.turn, f.traverse), (0, 1))
        f = gamepad.combine(InputFrame(0, 0, 0, False, 1), InputFrame(0, 0, 0, False, 0))
        self.assertEqual(f.traverse, 1)


class TurretSimTests(unittest.TestCase):
    def test_turret_rates_by_vehicle(self):
        for vid, deg in (("small", 200), ("mbt", 90), ("large", 30)):
            w, t = field(vid)
            for _ in range(30):                                  # half a second
                w.step({t.id: traverse(RIGHT)})
            self.assertAlmostEqual(math.degrees(t.turret), deg / 2, delta=0.01, msg=vid)
            self.assertEqual(t.angle, 0.0)                      # the hull didn't move

    def test_turret_turns_with_the_hull(self):
        w, t = field("mbt")
        for _ in range(30):
            w.step({t.id: traverse(LEFT, turn=RIGHT)})          # hull +60, turret -45
        self.assertAlmostEqual(math.degrees(t.angle), 60, delta=0.01)
        self.assertAlmostEqual(math.degrees(t.turret), -45, delta=0.01)
        self.assertAlmostEqual(math.degrees(t.aim_angle), 15, delta=0.01)

    def test_shell_flies_where_the_turret_points(self):
        w, t = field("mbt")
        target = w.add_tank("blue", False, 1, "mbt")
        target.x, target.y = t.x, t.y + 40                       # straight "south" of us
        for _ in range(60):                                      # turret 90 deg right
            w.step({t.id: traverse(RIGHT)})
        self.assertAlmostEqual(t.turret, math.pi / 2, delta=1e-6)
        ev = w.step({t.id: traverse(0, fire=True)})
        shot = [e for e in ev if e["type"] == "fire"][0]
        self.assertAlmostEqual(shot["angle"], math.pi / 2, delta=1e-6)
        s = w.shells[0]
        self.assertAlmostEqual(s.vx, 0.0, delta=1e-6)
        self.assertGreater(s.vy, 0)
        tip = t.barrel_tip()
        self.assertGreater(tip[1], t.y + t.hw)                   # muzzle out to the side
        hits = []
        for _ in range(60):
            hits += [e for e in w.step({}) if e["type"] == "hit_tank"]
        self.assertEqual(hits[0]["tank"], target.id)

    def test_tank_destroyer_has_no_turret(self):
        td = vehicles.TD
        self.assertFalse(td.has_turret)
        self.assertEqual((td.hit_points, td.shell_damage), (68, 200))
        self.assertEqual(td.length, vehicles.SMALL.length)      # the Small hull
        self.assertEqual(td.speed, vehicles.MBT.speed)          # Medium speed
        w, t = field("td")
        for _ in range(60):
            w.step({t.id: traverse(RIGHT)})
        self.assertEqual(t.turret, 0.0)
        ev = w.step({t.id: traverse(RIGHT, fire=True)})
        self.assertEqual([e for e in ev if e["type"] == "fire"][0]["angle"], 0.0)

    def test_respawn_straightens_the_turret(self):
        w, t = field("mbt")
        t.turret = 1.0
        w.respawn(t, w.spawns[0])
        self.assertEqual(t.turret, 0.0)

    def test_wreck_keeps_turret_angle(self):
        w, t = field("mbt")
        killer = w.add_tank("blue", False, 1, "large")
        killer.x, killer.y, killer.angle = t.x - 30, t.y, 0.0
        t.turret = 0.7
        for _ in range(120):
            w.step({killer.id: InputFrame(0, 0, 0, True)})
            if not t.alive:
                break
        self.assertAlmostEqual(w.wrecks[0].turret, 0.7, places=6)


class TurretNetworkTests(unittest.TestCase):
    def test_snapshot_carries_turret(self):
        w, t = field("small")
        t.turret, t.traversing = -2.5, -1
        w.wrecks.append(Wreck(50, 9, "red", False, 5, 5, 0, 2.8, 1.4, 3, "mbt", 1.25))
        snap = protocol.unpack_snapshot(protocol.pack_snapshot(w, None))
        self.assertAlmostEqual(snap["tanks"][t.id]["turret"], -2.5, places=5)
        self.assertEqual(snap["tanks"][t.id]["traversing"], -1)
        self.assertAlmostEqual(snap["wrecks"][50]["turret"], 1.25, places=5)

    def test_client_predicts_and_host_agrees_on_turret(self):
        class Clock:
            t = 0.0

            def __call__(self):
                return self.t
        clock = Clock()
        turn_turret = lambda client, seq: InputFrame(seq, 0, 0, False, 1)   # noqa: E731
        g = LocalGame(4242, "medium", NetSimConfig(latency_ms=50), clock, ai_levels=[1],
                      player_input=turn_turret)
        g.mode_index = MODES.index("idle")          # the AI tank sits still
        for _ in range(240):
            clock.t += 1 / 60
            g.tick()
        host_t = g.host.world.tanks[g.player.tank_id]
        own = g.player.world.tanks[g.player.tank_id]
        self.assertNotAlmostEqual(host_t.turret, 0.0, places=2)
        # the client is ahead by its unacknowledged inputs, never behind
        lead = (own.turret - host_t.turret) % math.tau
        self.assertLess(lead, math.radians(90) * 0.3)


class TurretAITests(unittest.TestCase):
    def _aim_only(self, vid):
        w, me = field(vid)
        target = w.add_tank("blue", False, 1, "mbt")
        target.x, target.y = me.x, me.y + 50                     # south, standing still
        b = Brain(me.id, 10, AITeam(), seed=1, targets_fn=lambda w: [target])
        b.apply_level_to_tank(me)
        for _ in range(60 * 4):
            w.step({me.id: b.get_input(w, mode="aim")})
        return me

    def test_turreted_ai_aims_with_the_turret(self):
        me = self._aim_only("mbt")
        self.assertEqual(me.angle, 0.0)                         # hull never turned
        self.assertAlmostEqual(me.aim_angle, math.pi / 2, delta=math.radians(5))

    def test_tank_destroyer_ai_aims_with_the_hull(self):
        me = self._aim_only("td")
        self.assertEqual(me.turret, 0.0)
        self.assertAlmostEqual(me.angle, math.pi / 2, delta=math.radians(5))

    def test_turreted_ai_keeps_moving_in_a_fight(self):
        w, me = field("small", size=300)
        me.x, me.y = 150, 150
        target = w.add_tank("blue", False, 1, "large")
        target.x, target.y = 150, 180
        b = Brain(me.id, 8, AITeam(), seed=3, targets_fn=lambda w: [target])
        b.apply_level_to_tank(me)
        moving = shots = 0
        for _ in range(60 * 5):
            f = b.get_input(w)
            moving += bool(f.throttle)
            ev = w.step({me.id: f})
            shots += sum(1 for e in ev if e["type"] == "fire")
            if not target.alive:
                break
        self.assertGreater(moving, 60)                          # it drove while fighting
        self.assertGreater(shots, 0)


if __name__ == "__main__":
    unittest.main()
