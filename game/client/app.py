"""Main loop: fixed 60 Hz simulation with an accumulator, rendering decoupled and interpolated
(design doc §3.1). The game always runs through the network code.

Modes:
- single: host + player in this process (LocalGame), AI opponents, single-player rules
- host:   LAN host over UDP (LanHost): lobby, discovery, multiplayer rules
- join:   LAN client (LanClient); without an address it opens the server browser first
"""
import random
import time

import pygame

import config
from game import diag
from game.client.input import KeyboardInput
from game.client.render import Renderer
from game.net.discovery import DiscoveryClient
from game.net.lan import LanClient, LanHost, default_name
from game.net.localgame import MODES, LocalGame, bot_input
from game.net.transport import PRESETS, NetSimConfig
from game.version import GAME_VERSION, PROTOCOL_VERSION


def parse_address(text, default_port=config.GAME_PORT):
    host, _, port = text.strip().partition(":")
    return host, int(port) if port else default_port


class App:
    def __init__(self, fullscreen=config.FULLSCREEN, seed=None,
                 map_size=config.DEFAULT_MAP_SIZE, netsim=None, remote_bots=False,
                 mode="single", join=None, name=None, bot_level=None, ai_count=None,
                 ai_level=None, rounds=config.DEFAULT_ROUNDS_TO_WIN, port=config.GAME_PORT):
        self.fullscreen = fullscreen
        self.map_size = map_size
        self.seed = seed if seed is not None else random.randrange(1, 1_000_000)
        self.netcfg = NetSimConfig()
        self.preset_index = 0
        if netsim is not None:
            self.netcfg.copy_from(netsim)
            self.preset_index = -1
        self.remote_bots = remote_bots
        self.mode = mode
        self.join_text = join
        self.name = name or default_name()
        self.bot_level = bot_level
        self.ai_count = (0 if mode == "host" else 3) if ai_count is None else ai_count
        self.ai_level = ai_level or (3 if mode == "host" else 1)
        self.rounds = rounds
        self.port = port
        self.ai_mode = 0
        self.comms = False
        self.view_index = 0
        self.clock = pygame.time.Clock()
        self.keyboard = KeyboardInput()
        self.running = True
        self.game = None
        self.screen_state = "game"
        self.browser = None
        self.browser_sel = 0
        self.ip_text = ""
        self.message = ""
        self._over_since = None
        self._lobby_count, self._lobby_since = 0, 0.0
        self._make_screen()
        caption = f"Combat {GAME_VERSION}"
        if mode != "single":
            caption += f"  [{mode}: {self.name}{' (bot)' if bot_level else ''}]"
        pygame.display.set_caption(caption)
        if mode == "join" and not join:
            self.open_browser()
        else:
            self.new_game()

    # --- setup ---------------------------------------------------------------------------------
    def _make_screen(self):
        if self.fullscreen:
            self.screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            self.screen = pygame.display.set_mode(config.WINDOWED_SIZE)
        old = getattr(self, "renderer", None)
        self.renderer = Renderer(self.screen.get_size())
        if old is not None:
            self.renderer.show_boxes = old.show_boxes
            self.renderer.show_overlay = old.show_overlay
        self.arena_ready = False

    def _player_input(self):
        if self.bot_level:
            return bot_input(self.bot_level, random.randrange(1 << 30))
        return lambda client, seq: self.keyboard.sample(seq)

    def new_game(self):
        clock = time.perf_counter
        if self.game is not None:
            self.game.close()
        if self.mode == "host":
            self.game = LanHost(self.name, self.seed, self.map_size, self.netcfg, clock,
                                self._player_input(), ai_count=self.ai_count,
                                ai_level=self.ai_level, comms=self.comms,
                                rounds_to_win=self.rounds, port=self.port)
        elif self.mode == "join":
            self.game = LanClient(parse_address(self.join_text, self.port), self.name,
                                  self.netcfg, clock, self._player_input())
        else:
            self.game = LocalGame(self.seed, self.map_size, self.netcfg, clock,
                                  remote_bots=self.remote_bots, ai_level=self.ai_level,
                                  player_input=self._player_input(), comms=self.comms,
                                  bot_count=self.ai_count)
        self.game.mode_index = self.ai_mode
        self.screen_state = "game"
        self.map_version = -1
        self.view_index = 0
        self.arena_ready = False
        self.renderer.particles.clear()

    def open_browser(self):
        if self.game is not None:
            self.game.close()
            self.game = None
        if self.browser is None:
            self.browser = DiscoveryClient(time.perf_counter)
        self.screen_state = "browser"

    @property
    def viewed(self):
        return self.game.clients[self.view_index % len(self.game.clients)]

    # --- input -----------------------------------------------------------------------------------
    def _handle_events(self):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_F11:
                    self.fullscreen = not self.fullscreen
                    self._make_screen()
                elif self.screen_state == "browser":
                    self._browser_key(e)
                else:
                    self._game_key(e)

    def _browser_key(self, e):
        k = e.key
        games = self.browser.games()
        if k == pygame.K_ESCAPE:
            self.running = False
        elif k == pygame.K_UP:
            self.browser_sel = max(0, self.browser_sel - 1)
        elif k == pygame.K_DOWN:
            self.browser_sel = min(max(0, len(games) - 1), self.browser_sel + 1)
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.ip_text:
                self.join_text = self.ip_text
                self.new_game()
            elif games:
                addr, info = games[min(self.browser_sel, len(games) - 1)]
                if not self._compatible(info):
                    self.message = f"Version {info.get('version')} required"
                elif info.get("state") != "lobby":
                    self.message = "That match is already running"
                else:
                    self.join_text = f"{addr[0]}:{addr[1]}"
                    self.new_game()
        elif k == pygame.K_BACKSPACE:
            self.ip_text = self.ip_text[:-1]
        elif e.unicode and e.unicode in "0123456789.:":
            self.ip_text = (self.ip_text + e.unicode)[:21]

    @staticmethod
    def _compatible(info):
        return info.get("version") == GAME_VERSION and info.get("protocol") == PROTOCOL_VERSION

    def _game_key(self, e):
        k = e.key
        g = self.game
        if k == pygame.K_ESCAPE:
            if self.mode == "join" and self.browser is not None:
                self.open_browser()
            else:
                self.running = False
        elif k == pygame.K_F1:
            self.renderer.show_boxes = not self.renderer.show_boxes
        elif k == pygame.K_F3:
            self.renderer.show_overlay = not self.renderer.show_overlay
        elif k == pygame.K_F5:
            self.preset_index = (max(self.preset_index, 0) + 1) % len(PRESETS)
            self.netcfg.copy_from(PRESETS[self.preset_index])
        elif k == pygame.K_F6:
            self.view_index = (self.view_index + 1) % len(g.clients)
            self.renderer.particles.clear()
            self.arena_ready = False
        elif g.host is not None and k == pygame.K_F2:
            self.ai_mode = (self.ai_mode + 1) % len(MODES)
            g.mode_index = self.ai_mode
        elif g.host is not None and k == pygame.K_F4:
            self.ai_level = self.ai_level % 10 + 1
            g.set_ai_level(self.ai_level)
        elif g.host is not None and k == pygame.K_F8:
            self.comms = not self.comms
            g.set_comms(self.comms)
        elif self.mode == "host" and k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if g.rules.state == "over" or g.host.state == "abandoned":
                g.back_to_lobby()
            elif g.rules.state == "lobby":
                g.start()
        elif self.mode == "single":
            if k == pygame.K_F7:
                self.remote_bots = not self.remote_bots
                self.new_game()
            elif k == pygame.K_r:
                self.new_game()
            elif k == pygame.K_n:
                self.seed = random.randrange(1, 1_000_000)
                self.new_game()
            elif k == pygame.K_m:
                order = config.MAP_SIZE_ORDER
                self.map_size = order[(order.index(self.map_size) + 1) % len(order)]
                self.new_game()

    # --- HUD -------------------------------------------------------------------------------------
    def _hud(self, client, ticks):
        names = {}
        for tid, r in client.roster.items():
            names[tid] = f"{r['name']} L{r.get('level') or self.ai_level}" if r["is_ai"] \
                else r["name"]
            if self.remote_bots and r["name"].startswith("Remote"):
                names[tid] = f"{r['name']} L{self.ai_level}"
        now = client.clock()
        g = self.game
        lan = self.mode != "single"
        return {
            "player_id": client.tank_id,
            "viewing": client.name,
            "names": names,
            "dummy_mode": MODES[self.ai_mode],
            "ai_level": self.ai_level,
            "fps": self.clock.get_fps(),
            "ticks_frame": ticks,
            "seed": client.seed,
            "map_size": client.size_name,
            "netsim": self.netcfg.label(),
            "netsim_on": self.netcfg.active,
            "remote_bots": self.remote_bots,
            "ping": client.ping_ms,
            "corrections": client.corrections,
            "buffer": self._host_buffer(client),
            "comms": self.comms,
            "single": self.mode == "single" and not self.remote_bots,
            "score": client.score,
            "countdown": client.countdown(),
            "banners": [b for b in client.banners if b[1] > client.host_tick_now()],
            "game_over": client.game_over,
            "level_mult": g.level_mult(),
            # LAN
            "mode": self.mode,
            "lan": lan,
            "is_host": self.mode == "host",
            "can_start": self.mode == "host" and g.can_start(),
            "match": client.match,
            "roster": client.roster,
            "paused": None if client.paused is None else
            (client.paused["name"], max(0.0, client.paused["until"] - now)),
            "link_lost": client.link_lost_for(),
            "ghosts": {tid: max(0.0, until - now) for tid, until in client.ghosts.items()},
            "mp": client.mp,
            "results": client.results,
            "address": f"port {g.port}" if self.mode == "host" else self.join_text,
            "bot": self.bot_level,
        }

    def _host_buffer(self, client):
        if self.game.host is None:
            return None
        for p in self.game.host.peers.values():
            if p.tank_id == client.tank_id:
                return p.buffer
        return None

    def _bot_host_flow(self, now):
        state = self.game.rules.state
        if self.game.host.state == "abandoned":
            state = "over"
        humans = len(self.game.host.humans())
        if humans != self._lobby_count:         # someone joined: give others time to join
            self._lobby_count, self._lobby_since = humans, now
        if state == "lobby" and self.game.can_start() and now - self._lobby_since > 3.0:
            self.game.start()
        elif state == "over":
            if self._over_since is None:
                self._over_since = now
            elif now - self._over_since > 8.0:  # show the results, then play again
                self._over_since = None
                self.game.back_to_lobby()

    # --- loop ------------------------------------------------------------------------------------
    def _net_stats(self):
        g = self.game
        if g is None:
            return "no game"
        parts = []
        if g.host is not None and self.mode != "single":
            parts.append(g.host.stats())
        parts += [c.stats() for c in g.clients[:1]]
        return " | ".join(parts)

    def run(self):
        acc = 0.0
        last = time.perf_counter()
        stats = diag.FrameStats()
        try:
            while self.running:
                diag.frame_started()
                now = time.perf_counter()
                frame_dt = now - last
                last = now
                acc += min(frame_dt, 0.25)
                self._handle_events()
                if not self.running:
                    break
                if self.screen_state == "browser":
                    self.browser.poll()
                    self.renderer.draw_browser(self.screen, self.browser.games(),
                                               self.browser_sel, self.ip_text, self.message,
                                               self._compatible)
                    pygame.display.flip()
                    self.clock.tick(60)
                    continue

                ticks = 0
                if self.mode == "host" and self.bot_level:
                    self._bot_host_flow(now)    # nobody at the keyboard to press Enter
                t0 = time.perf_counter()
                while acc >= config.TICK and ticks < config.MAX_TICKS_PER_FRAME:
                    self.game.tick()
                    acc -= config.TICK
                    ticks += 1
                if ticks == config.MAX_TICKS_PER_FRAME:
                    acc = min(acc, config.TICK)
                t1 = time.perf_counter()

                client = self.viewed
                world, events = client.view()
                if world is None:
                    self.renderer.draw_waiting(self.screen, client)
                else:
                    if not self.arena_ready or self.map_version != client.map_version:
                        self.renderer.set_world(world, client.seed)
                        self.arena_ready = True
                        self.map_version = client.map_version
                    self.renderer.handle_events(events)
                    self.renderer.draw(self.screen, world, acc / config.TICK, frame_dt,
                                       self._hud(client, ticks))
                pygame.display.flip()
                stats.frame(now, frame_dt, ticks, t1 - t0, time.perf_counter() - t1,
                            self._net_stats)
                self.clock.tick(config.MAX_FPS)
        except Exception:
            diag.log.critical("crash in the main loop", exc_info=True)
            raise
        finally:
            if self.game is not None:
                self.game.close()
            if self.browser is not None:
                self.browser.close()
