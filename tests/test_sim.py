"""Headless simulation tests (design doc §13). Run:  python -m unittest discover tests"""
import math
import unittest

import config
from game.sim import geom, testmap
from game.sim.inputs import InputFrame
from game.sim.world import Building, Settings, World

FWD = InputFrame(0, 1, 0, False)
FIRE = InputFrame(0, 0, 0, True)


def empty_world(size=100, buildings=(), reload_s=1.5):
    spawns = [(10, 50, 0.0), (90, 50, math.pi), (50, 10, math.pi / 2), (50, 90, -math.pi / 2)]
    return World(size, list(buildings), spawns, Settings(reload_s))


def run(world, inputs, ticks):
    events = []
    for _ in range(ticks):
        events += world.step(inputs)
    return events


class InputFrameTests(unittest.TestCase):
    def test_pack_roundtrip(self):
        for thr in (-1, 0, 1):
            for turn in (-1, 0, 1):
                for fire in (False, True):
                    f = InputFrame(123456, thr, turn, fire)
                    self.assertEqual(InputFrame.unpack(f.pack()), f)


class GeomTests(unittest.TestCase):
    def test_rect_overlap_and_touching(self):
        a = geom.rect_corners(0, 0, 2, 2)
        self.assertTrue(geom.rects_overlap(a, geom.rect_corners(1, 1, 2, 2)))
        self.assertFalse(geom.rects_overlap(a, geom.rect_corners(2, 0, 2, 2)))  # touching

    def test_rotated_overlap(self):
        box = geom.rect_corners(0, 0, 2, 2)
        diamond = geom.obb_corners(3.5, 1, math.pi / 4, 1, 1)   # reaches to x ~2.09
        self.assertFalse(geom.rects_overlap(box, diamond))
        diamond = geom.obb_corners(3.3, 1, math.pi / 4, 1, 1)   # reaches to x ~1.89
        self.assertTrue(geom.rects_overlap(box, diamond))

    def test_segment_aabb(self):
        self.assertAlmostEqual(geom.segment_aabb(0, 1, 10, 1, 5, 0, 2, 2), 0.5)
        self.assertIsNone(geom.segment_aabb(0, 5, 10, 5, 5, 0, 2, 2))

    def test_moving_points_meet_head_on(self):
        t = geom.moving_points_meet((0, 0), (10, 0), (10, 0), (-10, 0), 1.0)
        self.assertAlmostEqual(t, 0.45)


class MovementTests(unittest.TestCase):
    def test_drives_forward_at_full_speed(self):
        w = empty_world()
        t = w.add_tank("red", False, 0)
        run(w, {t.id: FWD}, 60)
        # 1 s of driving, minus a little for the 0.15 s acceleration
        self.assertGreater(t.x - 10, t.vtype.speed * 0.85)
        self.assertLess(t.x - 10, t.vtype.speed * 1.0 + 1e-6)

    def test_turns_full_circle_in_three_seconds(self):
        w = empty_world()
        t = w.add_tank("red", False, 0)
        run(w, {t.id: InputFrame(0, 0, 1, False)}, 180)
        diff = (t.angle - 0.0 + math.pi) % math.tau - math.pi
        self.assertAlmostEqual(diff, 0.0, places=6)
        self.assertAlmostEqual((t.x, t.y), (10, 50))

    def test_left_key_turns_counter_clockwise(self):
        w = empty_world()
        t = w.add_tank("red", False, 0)
        run(w, {t.id: InputFrame(0, 0, -1, False)}, 15)
        self.assertLess((t.angle + math.pi) % math.tau - math.pi, 0)  # y-down: negative = CCW

    def test_stops_at_wall(self):
        w = empty_world(buildings=[Building(30, 40, 10, 20)])
        t = w.add_tank("red", False, 0)
        run(w, {t.id: FWD}, 120)
        self.assertLessEqual(t.x + t.hl, 30 + 1e-6)
        self.assertGreater(t.x + t.hl, 29.0)

    def test_slides_along_wall(self):
        w = empty_world(buildings=[Building(30, 0, 10, 100)])
        t = w.add_tank("red", False, 0)
        t.angle = math.radians(30)   # down-right into the wall
        run(w, {t.id: FWD}, 120)
        self.assertLess(t.x + t.hl, 31)
        self.assertGreater(t.y, 60)  # kept sliding down

    def test_stays_inside_arena(self):
        w = empty_world()
        t = w.add_tank("red", False, 0)
        t.angle = math.pi
        run(w, {t.id: FWD}, 120)
        for cx, cy in t.corners():
            self.assertGreaterEqual(cx, -1e-6)

    def test_tanks_block_each_other(self):
        w = empty_world()
        a = w.add_tank("red", False, 0)
        b = w.add_tank("blue", False, 1)
        run(w, {a.id: FWD, b.id: FWD}, 240)
        self.assertFalse(geom.rects_overlap(a.corners(), b.corners()))
        self.assertLess(a.x, b.x)


class LevelScalingTests(unittest.TestCase):
    def test_speed_and_turn_multipliers(self):
        w = empty_world(size=400)
        a = w.add_tank("red", False, 0)
        b = w.add_tank("ai", True, 2)
        b.x, b.y, b.angle = 10, 200, 0.0
        b.speed_mult = b.turn_mult = 0.5
        run(w, {a.id: FWD, b.id: FWD}, 120)
        self.assertAlmostEqual((b.x - 10) / (a.x - 10), 0.5, places=2)


class ShellTests(unittest.TestCase):
    def test_reload_time(self):
        # wall close by, so the shell ends quickly and only the reload limits firing
        w = empty_world(buildings=[Building(25, 0, 5, 100)])
        t = w.add_tank("red", False, 0)
        ev = run(w, {t.id: FIRE}, 90)
        self.assertEqual(len([e for e in ev if e["type"] == "fire"]), 1)
        ev = run(w, {t.id: FIRE}, 1)
        self.assertEqual(len([e for e in ev if e["type"] == "fire"]), 1)  # tick 90: 1.5 s

    def test_one_shell_in_flight(self):
        w = empty_world(size=400)
        t = w.add_tank("red", False, 0)
        ev = run(w, {t.id: FIRE}, 200)   # shell needs ~5 s to cross; reload is 1.5 s
        self.assertEqual(len([e for e in ev if e["type"] == "fire"]), 1)

    def test_reload_time_setting(self):
        w = empty_world(reload_s=0.5)
        t = w.add_tank("red", False, 0)
        self.assertEqual(w.reload_total_ticks(t), 30)

    def test_shell_hits_wall(self):
        w = empty_world(buildings=[Building(40, 40, 10, 20)])
        t = w.add_tank("red", False, 0)
        ev = run(w, {t.id: FIRE}, 30)
        hits = [e for e in ev if e["type"] == "hit_wall"]
        self.assertEqual(len(hits), 1)
        self.assertAlmostEqual(hits[0]["x"], 40 - config.SHELL_RADIUS, places=5)
        self.assertFalse(t.shell_in_flight)

    def test_shell_destroys_tank_and_leaves_wreck(self):
        w = empty_world()
        a = w.add_tank("red", False, 0)
        b = w.add_tank("ai", True, 1)
        ev = run(w, {a.id: FIRE}, 60)
        dead = [e for e in ev if e["type"] == "tank_destroyed"]
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0]["by"], a.id)
        self.assertFalse(b.alive)
        self.assertEqual(len(w.wrecks), 1)

    def test_wreck_blocks_tank_and_shell(self):
        w = empty_world()
        a = w.add_tank("red", False, 0)
        w.add_tank("ai", True, 1)
        run(w, {a.id: FIRE}, 60)
        ev = run(w, {a.id: FIRE}, 120)
        self.assertTrue(any(e["type"] == "hit_wreck" for e in ev))
        run(w, {a.id: FWD}, 300)
        self.assertFalse(geom.rects_overlap(a.corners(), w.wrecks[0].corners()))

    def test_head_on_shells_cancel(self):
        w = empty_world(size=400)
        a = w.add_tank("red", False, 0)
        b = w.add_tank("blue", False, 1)
        b.x = 300
        ev = run(w, {a.id: FIRE, b.id: FIRE}, 1)
        ev += run(w, {}, 150)
        self.assertEqual(len([e for e in ev if e["type"] == "shell_cancel"]), 1)
        self.assertTrue(a.alive and b.alive)
        self.assertEqual(w.shells, [])

    def test_fast_shells_cannot_tunnel_through_each_other(self):
        # place shells so that they would swap sides within one tick
        w = empty_world(size=400)
        a = w.add_tank("red", False, 0)
        b = w.add_tank("blue", False, 1)
        b.x = a.x + 2 * (a.hl + a.vtype.barrel) + a.vtype.shell_speed * config.TICK * 0.5
        ev = run(w, {a.id: FIRE, b.id: FIRE}, 3)
        types = [e["type"] for e in ev]
        self.assertNotIn("tank_destroyed", types)

    def test_point_blank_against_wall(self):
        w = empty_world(buildings=[Building(10 + 2.8 + 0.5, 0, 10, 100)])
        t = w.add_tank("red", False, 0)
        ev = run(w, {t.id: FIRE}, 1)
        self.assertTrue(any(e["type"] == "hit_wall" for e in ev))
        self.assertEqual(w.shells, [])


class WreckLifetimeTests(unittest.TestCase):
    def test_ai_wreck_disappears_after_60s_human_stays(self):
        w = empty_world()
        a = w.add_tank("red", False, 0)
        b = w.add_tank("ai", True, 1)
        c = w.add_tank("blue", False, 2)
        b.hp = 0
        w._destroy_tank(b, a.id, [])
        c.hp = 0
        w._destroy_tank(c, a.id, [])
        self.assertEqual(len(w.wrecks), 2)
        run(w, {}, int(config.AI_WRECK_LIFETIME_S * config.TICK_RATE) + 1)
        self.assertEqual([wr.is_ai for wr in w.wrecks], [False])


class TestMapTests(unittest.TestCase):
    def test_streets_wide_enough_and_spawns_clear(self):
        w = testmap.make_world()
        street = 2.5 * config.TANK_LENGTH
        bs = w.buildings
        for i, a in enumerate(bs):
            for b in bs[i + 1:]:
                gx = max(b.x - (a.x + a.w), a.x - (b.x + b.w))
                gy = max(b.y - (a.y + a.h), a.y - (b.y + b.h))
                self.assertGreaterEqual(max(gx, gy), street - 1e-9, (a, b))
        for i in range(4):
            t = w.add_tank("red", False, i)
            self.assertFalse(w._tank_blocked(t, t.x, t.y, t.angle))
            t.alive = False

    def test_four_way_symmetry(self):
        w = testmap.make_world()
        s = w.size
        rects = {(b.x, b.y, b.w, b.h) for b in w.buildings}
        rotated = {(s - y - h, x, h, wd) for (x, y, wd, h) in rects}
        self.assertEqual(rects, rotated)


if __name__ == "__main__":
    unittest.main()


class MapGenTests(unittest.TestCase):
    SEEDS = range(1, 61)

    def _maps(self):
        from game.sim import mapgen
        for size in config.MAP_SIZE_ORDER:
            for seed in self.SEEDS:
                yield mapgen, mapgen.generate(seed, size)

    def test_generated_maps_follow_the_rules(self):
        street = config.STREET_WIDTH
        for mapgen, m in self._maps():
            with self.subTest(size=m.size_name, seed=m.seed):
                rects = [(b.x, b.y, b.w, b.h) for b in m.buildings]
                lo, _ = config.MAP_BUILDINGS[m.size_name]
                self.assertGreaterEqual(len(rects), lo)
                # 4-way rotational symmetry
                self.assertEqual(set(rects), {mapgen.rotate_rect(r, m.size) for r in rects})
                # streets wide enough
                for i, a in enumerate(rects):
                    for b in rects[i + 1:]:
                        self.assertGreaterEqual(mapgen.gap(a, b), street - 1e-9)
                # against the wall, or a full street away from it
                for x, y, w, h in rects:
                    for d in (x, y, m.size - x - w, m.size - y - h):
                        self.assertTrue(d == 0 or d >= street - 1e-9)
                # spawns clear, covered from each other, all reachable, no pockets
                world = mapgen.make_world(m)
                for i in range(4):
                    t = world.add_tank("red", False, i)
                    self.assertFalse(world._tank_blocked(t, t.x, t.y, t.angle))
                    t.alive = False
                self.assertTrue(mapgen.spawn_lines_blocked(rects, m.size))
                self.assertTrue(mapgen.reachability_ok(rects, m.size))

    def test_same_seed_same_map(self):
        from game.sim import mapgen
        a = mapgen.generate(98765, "medium")
        b = mapgen.generate(98765, "medium")
        self.assertEqual(a.buildings, b.buildings)
        c = mapgen.generate(98766, "medium")
        self.assertNotEqual(a.buildings, c.buildings)
