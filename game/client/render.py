"""Draws the world with interpolation between simulation ticks. Build step 1 uses simple
ground and roofs; step 2 replaces them with the textured versions."""
import math
import os
import random

import pygame

import config
from game.client import arenaart, tankart, ui
from game.content import vehicles
from game.version import BUILD_STEP, GAME_VERSION

BG = (18, 19, 21)
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPLASH_FILES = ("CombatTank.png", "CombatTank.jpeg", "CombatTank.jpg")


def load_splash():
    """The title-screen picture from the project folder, or None if it isn't there."""
    for name in SPLASH_FILES:
        path = os.path.join(PROJECT_DIR, name)
        if os.path.exists(path):
            try:
                return pygame.image.load(path)
            except pygame.error:
                return None
    return None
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
        self.font_small = pygame.font.SysFont("consolas", max(12, self.sh // 62))
        self.fonts = {"normal": self.font, "big": self.font_big, "small": self.font_small}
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
            elif kind == "hit_tank" and not e.get("kill", True):
                for _ in range(14):                     # armor hit: bright metal sparks
                    a = rng.uniform(0, math.tau)
                    sp = rng.uniform(6, 18)
                    self.particles.append(Particle(e["x"], e["y"], math.cos(a) * sp,
                                                   math.sin(a) * sp, rng.uniform(0.15, 0.4),
                                                   0.18, rng.choice(((255, 240, 190),
                                                                     (255, 200, 110))), "spark"))
                self.particles.append(Particle(e["x"], e["y"], 0, 0, 0.12, 1.2,
                                               (255, 230, 170), "flash", 4.0))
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
            wv = vehicles.get(getattr(w, "vehicle", "mbt"))
            wk = k * wv.size_scale
            look = dict(wreck=True, turret=w.turret, art=wv.art)
            if left < fade:
                tankart.draw_tank_alpha(surf, sx, sy, w.angle, wk, w.color,
                                        255 * max(0.0, left / fade), **look)
            else:
                tankart.draw_tank(surf, sx, sy, w.angle, wk, w.color, **look)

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
            tk = k * t.vtype.size_scale
            tur = lerp_angle(t.prev_turret, t.turret, alpha)
            if getattr(t, "ghost", False):
                pulse = 70 + 50 * (0.5 + 0.5 * math.sin(pygame.time.get_ticks() / 180))
                tankart.draw_tank_alpha(surf, sx, sy, a, tk, t.color, pulse,
                                        track_l=t.track_l, track_r=t.track_r, turret=tur,
                                        art=t.vtype.art)
            else:
                tankart.draw_tank(surf, sx, sy, a, tk, t.color, t.track_l, t.track_r, recoil,
                                  turret=tur, art=t.vtype.art)
                self._health_bar(surf, t, sx, sy)
            if t.id == hud.get("player_id") and not getattr(t, "ghost", False):
                self._reload_arc(surf, world, t, sx, sy)
            else:
                name = hud.get("names", {}).get(t.id, "AI" if t.is_ai else "")
                left = hud.get("ghosts", {}).get(t.id)
                if left is not None:
                    name = f"{name}  reconnecting {left:.0f}"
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
        """Bottom-left: which way the player's hull faces (the arrow) and, for a turreted
        tank, where the gun points (the thin line), 0 = north (up), clockwise. The number is
        the gun's heading: that's where a shot goes."""
        p = world.tanks.get(hud.get("player_id"))
        if p is None or self.ox < 120:
            return
        r = int(min(self.ox * 0.32, self.sh * 0.1))
        th = self.font_big.get_linesize()
        cx, cy = int(min(self.ox / 2, r + 40)), int(self.sh - r - th - 24)
        a = lerp_angle(p.prev_angle, p.angle, self._alpha)
        gun = a + lerp_angle(p.prev_turret, p.turret, self._alpha)
        heading = (math.degrees(gun) + 90) % 360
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
        if p.vtype.has_turret:
            gtip = (cx + math.cos(gun) * (r - 2), cy + math.sin(gun) * (r - 2))
            pygame.draw.line(surf, (20, 20, 20), (cx, cy), gtip, 5)
            pygame.draw.line(surf, (255, 236, 170), (cx, cy), gtip, 3)
        pygame.draw.circle(surf, (20, 20, 20), (cx, cy), 3)
        img = self.font_big.render(f"{heading:05.1f}\u00b0", True, PANEL_TEXT)
        surf.blit(img, (cx - img.get_width() / 2, cy + r + 4))

    def _draw_center(self, surf, world, hud):
        """Countdown, round banners, floating score, game over."""
        mx, my = self.ox + self.side_px / 2, self.oy + self.side_px / 2

        def big(text, color, y_off=0, font=None):
            font = font or self.font_huge
            if font.size(text)[0] > self.side_px * 0.95:   # long banners: smaller font
                font = self.font_big
            img = font.render(text, True, color)
            shadow = font.render(text, True, (0, 0, 0))
            x, y = mx - img.get_width() / 2, my - img.get_height() / 2 + y_off
            surf.blit(shadow, (x + 3, y + 3))
            surf.blit(img, (x, y))
            return img.get_height()

        cd = hud.get("countdown", 0)
        if cd > 0:
            big(str(int(math.ceil(cd))), (255, 230, 150))
        showing_panel = hud.get("game_over") or (hud.get("match") == "over"
                                                 and hud.get("results"))
        for text, _, where in ([] if showing_panel else hud.get("banners", [])):
            if where is None:
                big(text, (255, 230, 150), -self.side_px * 0.15)
            else:
                sx, sy = self.to_screen(*where)
                img = self.font_big.render(text, True, (255, 230, 120))
                surf.blit(img, (sx - img.get_width() / 2, sy - self.scale * 6))
        if hud.get("lan"):
            self._draw_lan_center(surf, world, hud, big)
        go = hud.get("game_over")
        if go:
            st = go.get("stats") or {}
            rank = hud.get("high_score_rank")
            lines = [(f"Score {go['score']:,}", (240, 220, 150)),
                     (f"Kills {go['kills']}    Rounds cleared {go['rounds']}", PANEL_TEXT)]
            if rank:
                lines.append((f"NEW HIGH SCORE  #{rank}", (120, 230, 120)))
            if st:
                lines += [("", DIM_TEXT)] + self._stat_lines(st)
            lines += [("", DIM_TEXT), ("Enter / A: play again    Esc: menu", DIM_TEXT)]
            self._panel(surf, lines, "GAME OVER")

    def _panel(self, surf, lines, title=None):
        """A dark box in the middle of the arena with lines of (text, color)."""
        font = self.font
        lh = font.get_linesize()
        imgs = []
        if title:
            imgs.append(self.font_big.render(title, True, (240, 220, 150)))
        imgs += [font.render(t, True, c) for t, c in lines]
        w = max(i.get_width() for i in imgs) + 40
        h = sum(i.get_height() for i in imgs) + 30 + lh // 2
        box = pygame.Surface((w, h), pygame.SRCALPHA)
        box.fill((10, 12, 14, 215))
        bx = self.ox + (self.side_px - w) / 2
        by = self.oy + (self.side_px - h) / 2
        surf.blit(box, (bx, by))
        pygame.draw.rect(surf, (90, 92, 90), (bx, by, w, h), 1)
        y = by + 15
        for i, img in enumerate(imgs):
            if i == 0 and title:                # title centered, lines left-aligned
                surf.blit(img, (bx + (w - img.get_width()) / 2, y))
                y += img.get_height() + lh // 2
            else:
                surf.blit(img, (bx + 20, y))
                y += img.get_height()

    def _draw_lan_center(self, surf, world, hud, big):
        lost = hud.get("link_lost")
        if lost is not None:
            left = max(0.0, config.RECONNECT_WINDOW_S - lost)
            self._panel(surf, [(f"Reconnecting... {left:.0f}", PANEL_TEXT)],
                        "CONNECTION TO HOST LOST")
            return
        if hud.get("paused"):
            name, left = hud["paused"]
            self._panel(surf, [(f"Waiting for {name} to reconnect... {left:.0f}", PANEL_TEXT),
                               ("If they don't, the match is abandoned.", DIM_TEXT)],
                        "PAUSED")
            return
        match = hud.get("match")
        if match == "abandoned":
            self._panel(surf, [("The connection was lost and not restored in time.",
                                PANEL_TEXT), ("No winner.", DIM_TEXT), ("", DIM_TEXT),
                               ("Enter: back to the lobby" if hud.get("is_host")
                                else "Waiting for the host...", DIM_TEXT)],
                        "MATCH ABANDONED")
        elif match == "lobby":
            lines = []
            me = hud.get("player_id")
            for tid, r in sorted(hud.get("roster", {}).items()):
                col = tankart.PALETTES[r["color"]][2]
                what = f"AI level {r.get('level')}" if r["is_ai"] else "player"
                tank = vehicles.get(r.get("vehicle", vehicles.DEFAULT)).name
                if str(tid) == str(me):
                    tank = f"< {tank} >"
                    what = "you"
                lines.append((f"{r['name'][:16]:16}  {what:11}  {tank}", col))
            lines.append(("", DIM_TEXT))
            lines.append(("Left / Right: choose your tank", (240, 220, 150)))
            if hud.get("is_host"):
                lines.append(("Press Enter to start" if hud.get("can_start")
                              else "Waiting for another player to join...",
                              (240, 220, 150) if hud.get("can_start") else DIM_TEXT))
            else:
                lines.append(("Waiting for the host to start...", DIM_TEXT))
            self._panel(surf, lines, "LOBBY")
        elif match == "over" and hud.get("results"):
            res = hud["results"]
            lines = [(f"{'':13}{'wins':>5}{'kills':>6}{'AI':>4}{'deaths':>7}{'shots':>6}"
                      f"{'hit%':>6}{'longest':>8}{'driven':>7}{'streak':>7}", DIM_TEXT)]
            for r in res["rows"]:
                col = tankart.PALETTES[r["color"]][2] if not r.get("left") else DIM_TEXT
                lines.append((f"{r['name'][:12]:13}{r['wins']:>5}{r['kills_human']:>6}"
                              f"{r['kills_ai']:>4}{r['deaths']:>7}{r.get('shots', 0):>6}"
                              f"{r['accuracy']:>6}{r.get('longest_hit', 0):>7.1f}t"
                              f"{r.get('distance', 0):>6}t{r.get('best_streak', 0):>7}", col))
            lines.append(("", DIM_TEXT))
            lines.append(("longest = longest hit, driven = distance, in tank lengths (t)",
                          DIM_TEXT))
            for r in res["rows"]:
                extras = []
                if r.get("nemesis"):
                    extras.append(f"nemesis {r['nemesis']}")
                if r.get("favorite_victim"):
                    extras.append(f"favorite target {r['favorite_victim']}")
                if extras:
                    lines.append((f"{r['name'][:12]}: " + ", ".join(extras), DIM_TEXT))
            lines.append(("", DIM_TEXT))
            lines.append(("Enter / A: back to the lobby" if hud.get("is_host")
                          else "Waiting for the host...", DIM_TEXT))
            title = f"{res['winner'].upper()} WINS THE MATCH" if res.get("winner") \
                else "MATCH OVER"
            self._panel(surf, lines, title)

    @staticmethod
    def _stat_lines(st):
        out = [(f"Shots {st.get('shots', 0)}   Hits {st.get('hits', 0)}   "
                f"Accuracy {st.get('accuracy', 0)}%", PANEL_TEXT),
               (f"Longest hit {st.get('longest_hit', 0):.1f} tank lengths   "
                f"Best streak {st.get('best_streak', 0)}", PANEL_TEXT),
               (f"Distance driven {st.get('distance', 0)} tank lengths   "
                f"Time alive {st.get('time_alive', 0)} s", PANEL_TEXT)]
        if st.get("nemesis"):
            out.append((f"Destroyed by {st['nemesis']}", DIM_TEXT))
        return out

    def _splash_bg(self):
        """The splash picture scaled to cover the screen, anchored bottom-right (where the
        tanks are); cached per screen size. None without the picture."""
        if not hasattr(self, "_splash_src"):
            self._splash_src = load_splash()
        if self._splash_src is None:
            return None
        cached = getattr(self, "_splash_scaled", None)
        if cached is None or cached[0] != (self.sw, self.sh):
            iw, ih = self._splash_src.get_size()
            scale = max(self.sw / iw, self.sh / ih)
            img = pygame.transform.smoothscale(self._splash_src,
                                               (max(1, round(iw * scale)), max(1, round(ih * scale))))
            bg = pygame.Surface((self.sw, self.sh)).convert()
            bg.blit(img, (self.sw - img.get_width(), self.sh - img.get_height()))
            self._splash_scaled = ((self.sw, self.sh), bg)
        return self._splash_scaled[1]

    def draw_menu_screen(self, surf, menu, extra=None):
        title_screen = extra is not None and extra[0] == "high scores"
        splash = self._splash_bg() if title_screen else None
        if splash is not None:
            surf.blit(splash, (0, 0))
        else:
            surf.fill(BG)
            for i, color in enumerate(("red", "blue", "green", "white", "ai")):
                tankart.draw_tank(surf, self.sw * 0.08, self.sh * (0.18 + i * 0.15),
                                  -math.pi / 2, max(6, self.sh / 110), color, 0.3, 0.3)
        x0 = self.sw * (0.08 if splash is not None else 0.18)
        width = self.sw * (0.42 if title_screen else 0.55)
        area = (x0, self.sh * 0.08, width, self.sh * 0.84)
        ui.draw_menu(surf, menu, self.fonts, area,
                     footer="Arrows / D-pad move, Enter / A select, Esc / B back, "
                            "Left/Right change values. Mouse works too.  F12: screenshot.")
        if title_screen:
            # under the menu on the dark left side, clear of the tanks in the picture
            x, y = x0, self.sh * 0.47
            lh = self.font_small.get_linesize() + 2
            y += self._text(surf, "HIGH SCORES", x, y, (240, 220, 150)) + 4
            scores = extra[1]
            if not scores:
                self._text(surf, "No scores yet: play single player!", x, y, DIM_TEXT,
                           self.font_small)
            for i, e in enumerate(scores, start=1):
                self._text(surf, f"{i:>2}. {e['name'][:12]:12} {e['score']:>9,}  "
                                 f"{e.get('kills', 0):>3} kills", x, y,
                           PANEL_TEXT if i > 1 else (240, 220, 150), self.font_small)
                self._text(surf, e.get('settings', ''), x + self.sw * 0.25, y, DIM_TEXT,
                           self.font_small)
                y += lh

    def draw_toast(self, surf, text):
        img = self.font_small.render(text, True, (240, 220, 150))
        pad = 8
        box = pygame.Surface((img.get_width() + pad * 2, img.get_height() + pad), pygame.SRCALPHA)
        box.fill((0, 0, 0, 180))
        box.blit(img, (pad, pad // 2))
        surf.blit(box, ((self.sw - box.get_width()) / 2, self.sh * 0.02))

    def draw_pause(self, surf, menu):
        shade = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        surf.blit(shade, (0, 0))
        w = self.side_px * 0.6
        area = (self.ox + (self.side_px - w) / 2 + 20, self.oy + self.side_px * 0.3, w,
                self.side_px * 0.5)
        ui.draw_menu(surf, menu, self.fonts, area)

    def draw_browser(self, surf, games, selected, ip_text, message, compatible,
                     vehicle_name=""):
        surf.fill(BG)
        x, y = self.sw * 0.25, self.sh * 0.12
        lh = self.font.get_linesize()
        y += self._text(surf, "JOIN NETWORK GAME", x, y, (230, 220, 190), self.font_big) + lh
        y += self._text(surf, "Searching the local network for games...", x, y, DIM_TEXT) + lh
        if not games:
            y += self._text(surf, "(none found yet)", x, y, DIM_TEXT)
        for i, (addr, info) in enumerate(games):
            ok = compatible(info)
            col = PANEL_TEXT if ok else (110, 110, 110)
            if i == selected:
                pygame.draw.rect(surf, (50, 54, 60), (x - 10, y - 2, self.sw * 0.5, lh + 4))
            status = info.get("state", "?")
            line = (f"{info.get('host_name', '?')[:16]:16}  {addr[0]}:{addr[1]:<6} "
                    f"{info.get('size', '?'):7} players {info.get('humans', '?')}/"
                    f"{info.get('max_humans', '?')}  AI {info.get('ai', 0)}  {status}")
            if not ok:
                line += f"   version {info.get('version')} required"
            y += self._text(surf, line, x, y, col)
        y += lh * 2
        if vehicle_name:
            y += self._text(surf, f"Your tank:  <  {vehicle_name}  >", x, y, (240, 220, 150))
            y += lh // 2
        y += self._text(surf, "Up/Down select, Left/Right change tank, Enter join", x, y,
                        DIM_TEXT)
        y += self._text(surf, "Or type an address (e.g. 192.168.1.20 or 192.168.1.20:41971) "
                        "and press Enter:", x, y, DIM_TEXT)
        y += self._text(surf, "> " + ip_text + "_", x, y, (240, 220, 150), self.font_big)
        y += lh
        if message:
            y += self._text(surf, message, x, y, (230, 110, 90))
        self._text(surf, f"Combat v{GAME_VERSION}    Esc / B back", x, self.sh - lh * 2,
                   DIM_TEXT)

    def draw_waiting(self, surf, client):
        surf.fill(BG)
        if client.state == "rejected":
            msg = f"Rejected: {client.reject_reason}"
        elif client.state == "host_lost":
            msg = "Host disconnected  (Esc)"
        else:
            msg = f"Connecting to {client.host[0] if isinstance(client.host, tuple) else 'host'}..."
        img = self.font_big.render(msg, True, PANEL_TEXT)
        surf.blit(img, ((self.sw - img.get_width()) / 2, (self.sh - img.get_height()) / 2))

    def _health_bar(self, surf, t, sx, sy):
        """Small bar under a damaged tank (none at full health, so one-hit tanks stay clean)."""
        full = t.vtype.hit_points
        if t.hp >= full or t.hp <= 0:
            return
        frac = t.hp / full
        w = max(16, t.vtype.length * self.scale)
        h = max(3, int(self.scale * 0.45))
        x = sx - w / 2
        y = sy + (t.hl + 1.3) * self.scale
        pygame.draw.rect(surf, (20, 20, 20), (x - 1, y - 1, w + 2, h + 2))
        col = (90, 200, 90) if frac > 0.6 else (230, 200, 70) if frac > 0.3 else (230, 80, 60)
        pygame.draw.rect(surf, col, (x, y, w * frac, h))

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
            mode = hud.get("mode", "single")
            ai_lines = [f"F2   AI: {hud.get('dummy_mode', '')}",
                        f"F4   AI level {hud.get('ai_level', '')} "
                        f"(x{hud.get('level_mult', 1):.2f}, "
                        f"{world.settings.reload_s / hud.get('level_mult', 1):.1f}s)",
                        "F8   AI communication: " + ("on" if hud.get("comms") else "off")]
            lines = ["W / S       forward / reverse", "A / D       turn hull",
                     "Left/Right  turn turret", "Space       fire", ""]
            if mode == "single":
                lines += ["R    restart this map", "N    new random map",
                          f"M    map size: {hud.get('map_size', '')}"] + ai_lines + [
                          "F5   network simulator preset", "F6   view as next player",
                          "F7   targets as remote players: "
                          + ("on" if hud.get("remote_bots") else "off")]
            elif mode == "host":
                lines += ["Enter  start match / back to lobby"] + ai_lines + [
                          "F5   network simulator preset"]
            else:
                lines += ["F5   network simulator preset",
                          "Esc  leave (server list)" if hud.get("address") else ""]
            lines += ["F1   collision boxes", "F3   debug overlay", "F11  fullscreen",
                      "Esc  menu" + ("   (pad: Start)" if hud.get("pad") else "")]
            for line in lines:
                y += self._text(surf, line, x, y, PANEL_TEXT if line else DIM_TEXT)

            # right panel: player status
            rx = self.ox + self.side_px + 16
            ry = 16
            p = world.tanks.get(hud.get("player_id"))
            if p is not None:
                col = tankart.PALETTES[p.color][2]
                ry += self._text(surf, f"YOU  ({p.color.upper()})", rx, ry, col)
                ry += self._text(surf, f"{p.vtype.name}  reload "
                                 f"{world.reload_total_ticks(p) / config.TICK_RATE:.2f} s",
                                 rx, ry, DIM_TEXT) + 6
                if p.alive:
                    full = p.vtype.hit_points
                    bw = int(min(200, self.sw - rx - 16))
                    frac = max(0.0, p.hp / full)
                    col_hp = (90, 200, 90) if frac > 0.6 else (230, 200, 70) if frac > 0.3 \
                        else (230, 80, 60)
                    pygame.draw.rect(surf, (60, 60, 60), (rx, ry, bw, 12))
                    pygame.draw.rect(surf, col_hp, (rx, ry, int(bw * frac), 12))
                    ry += 16
                    ry += self._text(surf, f"Armor {p.hp:.0f} / {full:.0f}", rx, ry,
                                     DIM_TEXT) + 4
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
                    hint = " - press R" if hud.get("remote_bots") else ""
                    ry += self._text(surf, "DESTROYED" + hint, rx, ry, (230, 110, 90))
            ry += lh
            if hud.get("lan") and hud.get("mp"):
                mp = hud["mp"]
                ry += self._text(surf, f"FIRST TO {mp['rounds_to_win']}", rx, ry,
                                 (240, 220, 150)) + 2
                for r in mp["rows"]:
                    col = tankart.PALETTES[r["color"]][2] if not r["left"] else (100, 100, 100)
                    kills = r["kills_human"] + r["kills_ai"]
                    ry += self._text(surf, f"{r['name'][:12]:12} {r['wins']}  "
                                     f"K{kills} D{r['deaths']}", rx, ry, col)
                ry += lh
            if hud.get("lan"):
                ry += self._text(surf, f"{hud['mode'].upper()}  {hud.get('address') or ''}",
                                 rx, ry, DIM_TEXT)
                if hud.get("bot"):
                    ry += self._text(surf, f"Bot driving (level {hud['bot']})", rx, ry,
                                     (240, 200, 120))
            if hud.get("single"):
                sc = hud.get("score") or {}
                ry += self._text(surf, "SCORE", rx, ry, DIM_TEXT)
                ry += self._text(surf, f"{sc.get('score', 0):,}", rx, ry,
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
            ping, net = hud.get("ping"), hud.get("net_rtt")
            ry += self._text(surf, "Ping      " + ("--" if net is None else f"{net:.0f} ms"),
                             rx, ry, DIM_TEXT)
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
            fps = hud.get("fps", 0)
            lines = [f"fps {fps:.0f} ({1000 / fps:.1f} ms)" if fps else "fps --",
                     f"tick {world.tick}   ticks/frame {hud.get('ticks_frame', 0)}",
                     f"shells {len(world.shells)}  wrecks {len(world.wrecks)}  "
                     f"particles {len(self.particles)}"]
            net = hud.get("net") or {}
            r = net.get("rates") or {}
            ping, rtt = hud.get("ping"), hud.get("net_rtt")
            lines += [
                "-- network --",
                "ping (network) " + ("--" if rtt is None else f"{rtt:.0f} ms"),
                "input lag      " + ("--" if ping is None else f"{ping:.0f} ms") +
                ("" if ping is None or rtt is None else
                 f"  (= ping + {max(0, ping - rtt):.0f} ms buffering)"),
                f"snapshots {r.get('snaps', 0):.0f}/s, newest "
                + ("--" if net.get("snap_age") is None else f"{net['snap_age']:.0f} ms old"),
                f"drawn {net.get('interp_ms', 0):.0f} ms in the past, pending inputs "
                f"{net.get('pending', 0)}, corrections {hud.get('corrections', 0)}",
                f"in {r.get('pkts_in', 0):.0f} pkt/s {r.get('kb_in', 0):.1f} KB/s   "
                f"out {r.get('pkts_out', 0):.0f} pkt/s {r.get('kb_out', 0):.1f} KB/s",
            ]
            if hud.get("netsim_on"):
                lines.append(hud.get("netsim", ""))
            if net.get("peers"):
                lines.append("-- host: players --")
                lines += net["peers"]
            oy = self.oy + 6
            for line in lines:
                img = self.font.render(line, True, (120, 255, 120))
                bg = pygame.Surface((img.get_width() + 6, img.get_height()), pygame.SRCALPHA)
                bg.fill((0, 0, 0, 150))
                surf.blit(bg, (self.ox + 6, oy))
                surf.blit(img, (self.ox + 9, oy))
                oy += img.get_height()
