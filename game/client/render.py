"""Draws the world with interpolation between simulation ticks. Build step 1 uses simple
ground and roofs; step 2 replaces them with the textured versions."""
import math
import random

import pygame

import config
from game.client import arenaart, tankart
from game.version import BUILD_STEP, GAME_VERSION

BG = (18, 19, 21)
PANEL_TEXT = (200, 204, 196)
DIM_TEXT = (130, 134, 128)


def lerp(a, b, t):
    return a + (b - a) * t


def lerp_angle(a, b, t):
    d = (b - a + math.pi) % math.tau - math.pi
    return a + d * t


class Particle:
    __slots__ = ("x", "y", "vx", "vy", "life", "max_life", "size", "grow", "color", "kind")

    def __init__(self, x, y, vx, vy, life, size, color, kind="dot", grow=0.0):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.life = self.max_life = life
        self.size, self.grow, self.color, self.kind = size, grow, color, kind


class Renderer:
    def __init__(self, screen_size):
        self.sw, self.sh = screen_size
        self._layout(config.ARENA_SIZE)
        self.arena_surf = None
        self.arena_key = None
        self.particles = []
        self.rng = random.Random()
        self.font = pygame.font.SysFont("consolas", max(14, self.sh // 50))
        self.font_big = pygame.font.SysFont("consolas", max(28, self.sh // 16), bold=True)
        self.font_huge = pygame.font.SysFont("consolas", max(48, self.sh // 7), bold=True)
        self._alpha = 1.0
        self.show_boxes = False
        self.show_overlay = False

    # --- coordinates --------------------------------------------------------------
    def to_screen(self, x, y):
        return self.ox + x * self.scale, self.oy + y * self.scale

    # --- static arena -------------------------------------------------------------
    def _layout(self, size):
        self.arena_size = size
        side = min(self.sh, self.sw) - 2 * config.ARENA_MARGIN_PX
        self.scale = side / size
        self.side_px = side
        self.ox = (self.sw - side) / 2
        self.oy = (self.sh - side) / 2

    def set_world(self, world, seed):
        """Call when a new map starts: lays out the arena and pre-renders the ground."""
        self._layout(world.size)
        self.arena_surf = arenaart.build_arena(int(math.ceil(self.side_px)), self.scale, world,
                                               seed)
        self.arena_key = world
        self.particles.clear()

    # --- events -> effects ----------------------------------------------------------
    def handle_events(self, events):
        rng = self.rng
        for e in events:
            kind = e["type"]
            if kind == "fire":
                ca, sa = math.cos(e["angle"]), math.sin(e["angle"])
                self.particles.append(Particle(e["x"], e["y"], 0, 0, 0.07, 1.1, (255, 230, 150),
                                               "flash"))
                for _ in range(5):
                    a = e["angle"] + rng.uniform(-0.6, 0.6)
                    sp = rng.uniform(3, 9)
                    self.particles.append(Particle(e["x"] + ca * 0.3, e["y"] + sa * 0.3,
                                                   math.cos(a) * sp, math.sin(a) * sp,
                                                   rng.uniform(0.3, 0.6), 0.5,
                                                   (150, 146, 136), "smoke", 1.5))
            elif kind in ("hit_wall", "hit_edge", "hit_wreck"):
                for _ in range(8):
                    a = rng.uniform(0, math.tau)
                    sp = rng.uniform(2, 8)
                    self.particles.append(Particle(e["x"], e["y"], math.cos(a) * sp,
                                                   math.sin(a) * sp, rng.uniform(0.2, 0.5),
                                                   rng.uniform(0.25, 0.5), (170, 150, 120),
                                                   "smoke", 1.0))
            elif kind == "shell_cancel":
                for _ in range(12):
                    a = rng.uniform(0, math.tau)
                    sp = rng.uniform(8, 20)
                    self.particles.append(Particle(e["x"], e["y"], math.cos(a) * sp,
                                                   math.sin(a) * sp, rng.uniform(0.1, 0.3),
                                                   0.15, (255, 240, 180), "spark"))
            elif kind == "tank_destroyed":
                x, y = e["x"], e["y"]
                self.particles.append(Particle(x, y, 0, 0, 0.35, 2.0, (255, 220, 140), "flash",
                                               14.0))
                for _ in range(40):
                    a = rng.uniform(0, math.tau)
                    sp = rng.uniform(4, 22)
                    col = rng.choice(((255, 180, 60), (255, 120, 40), (255, 230, 150)))
                    self.particles.append(Particle(x, y, math.cos(a) * sp, math.sin(a) * sp,
                                                   rng.uniform(0.2, 0.7), rng.uniform(0.2, 0.5),
                                                   col, "spark"))
                for _ in range(18):
                    a = rng.uniform(0, math.tau)
                    sp = rng.uniform(1, 5)
                    self.particles.append(Particle(x, y, math.cos(a) * sp, math.sin(a) * sp,
                                                   rng.uniform(0.8, 1.8), rng.uniform(0.6, 1.2),
                                                   (60, 56, 52), "smoke", 1.8))

    def _update_particles(self, dt, world):
        alive = []
        for p in self.particles:
            p.life -= dt
            if p.life <= 0:
                continue
            p.x += p.vx * dt
            p.y += p.vy * dt
            drag = 0.9 if p.kind == "smoke" else 0.96
            p.vx *= drag ** (dt * 60)
            p.vy *= drag ** (dt * 60)
            p.size += p.grow * dt
            alive.append(p)
        self.particles = alive
        # wrecks smoke
        for w in world.wrecks:
            if self.rng.random() < dt * 6:
                self.particles.append(Particle(w.x + self.rng.uniform(-0.8, 0.8),
                                               w.y + self.rng.uniform(-0.8, 0.8),
                                               self.rng.uniform(-0.5, 0.5),
                                               self.rng.uniform(-1.5, -0.5),
                                               self.rng.uniform(1.0, 2.0), 0.5,
                                               (55, 52, 50), "smoke", 1.2))

    def _draw_particles(self, surf, kinds):
        k = self.scale
        for p in self.particles:
            if p.kind not in kinds:
                continue
            f = p.life / p.max_life
            x, y = self.to_screen(p.x, p.y)
            r = max(1, int(p.size * k))
            if p.kind in ("smoke", "flash"):
                a = int((150 if p.kind == "smoke" else 230) * f)
                tmp = pygame.Surface((r * 2 + 2, r * 2 + 2), pygame.SRCALPHA)
                pygame.draw.circle(tmp, (*p.color, a), (r + 1, r + 1), r)
                surf.blit(tmp, (x - r - 1, y - r - 1))
            else:
                pygame.draw.circle(surf, p.color, (int(x), int(y)), r)

    # --- frame ----------------------------------------------------------------------
    def draw(self, surf, world, alpha, dt, hud):
        if self.arena_surf is None or self.arena_key is not world:
            self.set_world(world, hud.get("seed", 0))
        self._alpha = alpha
        self._update_particles(dt, world)
        surf.fill(BG)
        surf.blit(self.arena_surf, (self.ox, self.oy))
        k = self.scale
        clip = surf.get_clip()
        surf.set_clip(pygame.Rect(int(self.ox), int(self.oy), int(self.side_px) + 1,
                                  int(self.side_px) + 1))

        # wrecks
        life = config.AI_WRECK_LIFETIME_S * config.TICK_RATE
        fade = config.WRECK_FADE_S * config.TICK_RATE
        for w in world.wrecks:
            sx, sy = self.to_screen(w.x, w.y)
            left = life - (world.tick - w.created_tick) if w.is_ai else fade + 1
            if left < fade:
                tankart.draw_tank_alpha(surf, sx, sy, w.angle, k, w.color,
                                        255 * max(0.0, left / fade), wreck=True)
            else:
                tankart.draw_tank(surf, sx, sy, w.angle, k, w.color, wreck=True)

        self._draw_particles(surf, ("smoke",))

        # tanks (interpolated)
        for t in world.tanks.values():
            if not t.alive:
                continue
            x = lerp(t.prev_x, t.x, alpha)
            y = lerp(t.prev_y, t.y, alpha)
            a = lerp_angle(t.prev_angle, t.angle, alpha)
            sx, sy = self.to_screen(x, y)
            age = (world.tick - t.last_fire_tick + alpha) / config.TICK_RATE
            recoil = 0.45 * max(0.0, 1.0 - age / 0.25)
            tankart.draw_tank(surf, sx, sy, a, k, t.color, t.track_l, t.track_r, recoil)
            if t.id == hud.get("player_id"):
                self._reload_arc(surf, world, t, sx, sy)
            else:
                name = hud.get("names", {}).get(t.id, "AI" if t.is_ai else "")
                lbl = self.font.render(name, True, (170, 172, 168))
                surf.blit(lbl, (sx - lbl.get_width() / 2, sy - (t.hl + 2.2) * k))
            if self.show_boxes:
                pts = [self.to_screen(*c) for c in t.corners(x, y, a)]
                pygame.draw.polygon(surf, (0, 255, 0), pts, 1)

        # shells
        for s in world.shells:
            x = lerp(s.prev_x, s.x, alpha)
            y = lerp(s.prev_y, s.y, alpha)
            sx, sy = self.to_screen(x, y)
            sp = math.hypot(s.vx, s.vy) or 1
            tx, ty = self.to_screen(x - s.vx / sp * 1.6, y - s.vy / sp * 1.6)
            pygame.draw.line(surf, (255, 200, 90), (tx, ty), (sx, sy), max(1, int(k * 0.25)))
            pygame.draw.circle(surf, (255, 248, 210), (int(sx), int(sy)),
                               max(2, int(config.SHELL_RADIUS * k)))

        self._draw_particles(surf, ("spark", "flash"))

        if self.show_boxes:
            for b in world.buildings:
                pygame.draw.rect(surf, (0, 255, 255), (*self.to_screen(b.x, b.y), b.w * k,
                                                      b.h * k), 1)
            for w in world.wrecks:
                pygame.draw.polygon(surf, (255, 128, 0),
                                    [self.to_screen(*c) for c in w.corners()], 1)
        surf.set_clip(clip)
        self._draw_panels(surf, world, hud)

    def _draw_compass(self, surf, world, hud):
        """Bottom-left: which way the player's tank faces, 0 = north (up), clockwise."""
        p = world.tanks.get(hud.get("player_id"))
        if p is None or self.ox < 120:
            return
        r = int(min(self.ox * 0.32, self.sh * 0.1))
        th = self.font_big.get_linesize()
        cx, cy = int(min(self.ox / 2, r + 40)), int(self.sh - r - th - 24)
        a = lerp_angle(p.prev_angle, p.angle, self._alpha)
        heading = (math.degrees(a) + 90) % 360
        pygame.draw.circle(surf, (32, 34, 36), (cx, cy), r)
        pygame.draw.circle(surf, (90, 92, 90), (cx, cy), r, 2)
        for deg in range(0, 360, 15):
            rad = math.radians(deg - 90)
            inner = r - (12 if deg % 90 == 0 else 8 if deg % 45 == 0 else 4)
            pygame.draw.line(surf, (150, 150, 145),
                             (cx + math.cos(rad) * inner, cy + math.sin(rad) * inner),
                             (cx + math.cos(rad) * (r - 1), cy + math.sin(rad) * (r - 1)),
                             2 if deg % 90 == 0 else 1)
        for label, deg in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
            rad = math.radians(deg - 90)
            img = self.font.render(label, True, (230, 120, 100) if label == "N" else PANEL_TEXT)
            lx = cx + math.cos(rad) * (r - 24) - img.get_width() / 2
            ly = cy + math.sin(rad) * (r - 24) - img.get_height() / 2
            surf.blit(img, (lx, ly))
        col = tankart.PALETTES[p.color][2]
        tip = (cx + math.cos(a) * (r - 6), cy + math.sin(a) * (r - 6))
        tail = (cx - math.cos(a) * (r * 0.35), cy - math.sin(a) * (r * 0.35))
        side = (math.cos(a + math.pi / 2) * r * 0.08, math.sin(a + math.pi / 2) * r * 0.08)
        pygame.draw.polygon(surf, col, [tip, (cx + side[0], cy + side[1]),
                                        tail, (cx - side[0], cy - side[1])])
        pygame.draw.circle(surf, (20, 20, 20), (cx, cy), 3)
        img = self.font_big.render(f"{heading:05.1f}\u00b0", True, PANEL_TEXT)
        surf.blit(img, (cx - img.get_width() / 2, cy + r + 4))

    def _draw_center(self, surf, world, hud):
        """Countdown, round banners, floating score, game over."""
        mx, my = self.ox + self.side_px / 2, self.oy + self.side_px / 2

        def big(text, color, y_off=0, font=None):
            img = (font or self.font_huge).render(text, True, color)
            shadow = (font or self.font_huge).render(text, True, (0, 0, 0))
            x, y = mx - img.get_width() / 2, my - img.get_height() / 2 + y_off
            surf.blit(shadow, (x + 3, y + 3))
            surf.blit(img, (x, y))
            return img.get_height()

        cd = hud.get("countdown", 0)
        if cd > 0:
            big(str(int(math.ceil(cd))), (255, 230, 150))
        for text, _, where in hud.get("banners", []):
            if where is None:
                big(text, (255, 230, 150), -self.side_px * 0.15)
            else:
                sx, sy = self.to_screen(*where)
                img = self.font_big.render(text, True, (255, 230, 120))
                surf.blit(img, (sx - img.get_width() / 2, sy - self.scale * 6))
        go = hud.get("game_over")
        if go:
            h = big("GAME OVER", (240, 110, 90), -40)
            big(f"Score {go['score']:,}   Kills {go['kills']}   Rounds {go['rounds']}",
                PANEL_TEXT, h / 2 + 10, self.font_big)
            big("R  play again", DIM_TEXT, h / 2 + 60, self.font)

    def draw_waiting(self, surf, client):
        surf.fill(BG)
        msg = ("Connecting..." if client.state != "rejected"
               else f"Rejected: {client.reject_reason}")
        img = self.font_big.render(msg, True, PANEL_TEXT)
        surf.blit(img, ((self.sw - img.get_width()) / 2, (self.sh - img.get_height()) / 2))

    def _reload_arc(self, surf, world, t, sx, sy):
        total = world.reload_total_ticks(t)
        frac = 1.0 - t.reload_ticks / total
        if t.shell_in_flight and t.reload_ticks == 0:
            frac = 0.999
        if frac >= 1.0:
            return
        r = (t.hl + 1.0) * self.scale
        rect = pygame.Rect(0, 0, r * 2, r * 2)
        rect.center = (sx, sy)
        pygame.draw.arc(surf, (240, 220, 120), rect, math.pi / 2, math.pi / 2 + frac * math.tau,
                        max(2, int(self.scale * 0.3)))

    def _text(self, surf, text, x, y, color=PANEL_TEXT, font=None):
        img = (font or self.font).render(text, True, color)
        surf.blit(img, (x, y))
        return img.get_height()

    def _draw_panels(self, surf, world, hud):
        lh = self.font.get_linesize()
        x = 16
        y = 16
        if self.ox > 160:
            y += self._text(surf, "COMBAT", x, y, (230, 220, 190), self.font_big) + 4
            y += self._text(surf, f"v{GAME_VERSION}  build step {BUILD_STEP}", x, y,
                            DIM_TEXT) + lh
            for line in ("W / Up      forward", "S / Down    reverse", "A / Left    turn left",
                         "D / Right   turn right", "Space       fire", "",
                         "R    restart this map", "N    new random map",
                         f"M    map size: {hud.get('map_size', '')}",
                         f"F2   AI: {hud.get('dummy_mode', '')}",
                         f"F4   AI level: {hud.get('ai_level', '')}  "
                         f"(speed x{hud.get('level_mult', 1):.2f}, reload "
                         f"{world.settings.reload_s / hud.get('level_mult', 1):.1f}s)",
                         "F8   AI communication: " + ("on" if hud.get("comms") else "off"),
                         "F5   network simulator preset",
                         "F6   view as next player",
                         "F7   targets as remote players: "
                         + ("on" if hud.get("remote_bots") else "off"),
                         "F1   collision boxes", "F3   debug overlay", "F11  fullscreen",
                         "Esc  quit"):
                y += self._text(surf, line, x, y, PANEL_TEXT if line else DIM_TEXT)

            # right panel: player status
            rx = self.ox + self.side_px + 16
            ry = 16
            p = world.tanks.get(hud.get("player_id"))
            if p is not None:
                col = tankart.PALETTES[p.color][2]
                ry += self._text(surf, f"YOU  ({p.color.upper()})", rx, ry, col) + 6
                if p.alive:
                    total = world.reload_total_ticks(p)
                    frac = 1.0 - p.reload_ticks / total
                    ready = world.is_loaded(p)
                    bw = int(min(200, self.sw - rx - 16))
                    pygame.draw.rect(surf, (60, 60, 60), (rx, ry, bw, 12))
                    pygame.draw.rect(surf, (120, 220, 120) if ready else (220, 180, 80),
                                     (rx, ry, int(bw * min(1.0, frac)), 12))
                    ry += 18
                    ry += self._text(surf, "LOADED" if ready else "loading...", rx, ry,
                                     DIM_TEXT)
                else:
                    ry += self._text(surf, "DESTROYED - press R", rx, ry, (230, 110, 90))
            ry += lh
            if hud.get("single"):
                sc = hud.get("score") or {}
                ry += self._text(surf, f"SCORE  {sc.get('score', 0):,}", rx, ry,
                                 (240, 220, 150), self.font_big) + 2
                ry += self._text(surf, f"Round   {sc.get('round', 1)}", rx, ry, PANEL_TEXT)
                ry += self._text(surf, f"Kills   {sc.get('kills', 0)}", rx, ry, PANEL_TEXT)
                names = hud.get("names", {})
                for tid, value in sorted((sc.get("values") or {}).items()):
                    t = world.tanks.get(tid)
                    dead = t is not None and not t.alive
                    ry += self._text(surf, f"  {names.get(tid, 'AI')}: {value:,}", rx, ry,
                                     (100, 100, 100) if dead else DIM_TEXT)
                ry += lh
            ry += self._text(surf, f"Map     {hud.get('map_size', '')} #{hud.get('seed', '')}",
                             rx, ry, DIM_TEXT)
            ry += self._text(surf, f"Reload  {world.settings.reload_s:.1f} s", rx, ry,
                             DIM_TEXT)
            ry += self._text(surf, f"Wrecks  {len(world.wrecks)}", rx, ry, DIM_TEXT)
            alive = sum(1 for t in world.tanks.values()
                        if t.alive and t.id != hud.get("player_id"))
            ry += self._text(surf, f"Targets {alive}", rx, ry, DIM_TEXT)
            ry += lh
            ry += self._text(surf, f"Viewing {hud.get('viewing', '')}", rx, ry, PANEL_TEXT)
            ping = hud.get("ping")
            ry += self._text(surf, "Input lag " + ("--" if ping is None else f"{ping:.0f} ms"),
                             rx, ry, DIM_TEXT)
            ry += self._text(surf, f"Corrections {hud.get('corrections', 0)}", rx, ry,
                             DIM_TEXT)
            if hud.get("buffer") is not None:
                ry += self._text(surf, f"Host input buffer {hud['buffer']}", rx, ry, DIM_TEXT)

        self._draw_compass(surf, world, hud)
        self._draw_center(surf, world, hud)

        if hud.get("netsim_on"):
            img = self.font.render(hud.get("netsim", ""), True, (255, 210, 120))
            bg = pygame.Surface((img.get_width() + 12, img.get_height() + 4), pygame.SRCALPHA)
            bg.fill((60, 20, 0, 190))
            bx = self.ox + (self.side_px - bg.get_width()) / 2
            surf.blit(bg, (bx, self.oy + self.side_px - bg.get_height() - 6))
            surf.blit(img, (bx + 6, self.oy + self.side_px - bg.get_height() - 4))

        if self.show_overlay:
            lines = [f"fps {hud.get('fps', 0):.0f}", f"tick {world.tick}",
                     f"ticks/frame {hud.get('ticks_frame', 0)}",
                     f"shells {len(world.shells)}", f"particles {len(self.particles)}"]
            oy = self.oy + 6
            for line in lines:
                img = self.font.render(line, True, (120, 255, 120))
                bg = pygame.Surface((img.get_width() + 6, img.get_height()), pygame.SRCALPHA)
                bg.fill((0, 0, 0, 150))
                surf.blit(bg, (self.ox + 6, oy))
                surf.blit(img, (self.ox + 9, oy))
                oy += img.get_height()
