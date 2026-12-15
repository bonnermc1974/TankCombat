"""Main loop: fixed 60 Hz simulation with an accumulator, rendering decoupled and interpolated
(design doc §3.1). The game always runs through the network code: a host and clients inside
this process (LocalGame), each link passing through the network simulator."""
import random
import time

import pygame

import config
from game.client.input import KeyboardInput
from game.client.render import Renderer
from game.net.localgame import MODES, LocalGame
from game.net.transport import PRESETS, NetSimConfig
from game.version import GAME_VERSION


class App:
    def __init__(self, fullscreen=config.FULLSCREEN, seed=None,
                 map_size=config.DEFAULT_MAP_SIZE, netsim=None, remote_bots=False):
        self.fullscreen = fullscreen
        self.map_size = map_size
        self.seed = seed if seed is not None else random.randrange(1, 1_000_000)
        self.netcfg = NetSimConfig()
        self.preset_index = 0
        if netsim is not None:
            self.netcfg.copy_from(netsim)
            self.preset_index = -1
        self.remote_bots = remote_bots
        self.ai_level = 1
        self.ai_mode = 0
        self.comms = False
        self.view_index = 0
        self.clock = pygame.time.Clock()
        self.keyboard = KeyboardInput()
        self.running = True
        self.game = None
        self._make_screen()
        pygame.display.set_caption(f"Combat {GAME_VERSION}")
        self.new_game()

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

    def new_game(self):
        """(Re)start on the map given by self.seed and self.map_size."""
        self.game = LocalGame(self.seed, self.map_size, self.netcfg, time.perf_counter,
                              remote_bots=self.remote_bots, ai_level=self.ai_level,
                              player_input=lambda client, seq: self.keyboard.sample(seq),
                              comms=self.comms)
        self.game.mode_index = self.ai_mode
        self.map_version = -1
        self.view_index = 0
        self.arena_ready = False
        self.renderer.particles.clear()

    @property
    def viewed(self):
        return self.game.clients[self.view_index % len(self.game.clients)]

    def _handle_events(self):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.running = False
            elif e.type == pygame.KEYDOWN:
                k = e.key
                if k == pygame.K_ESCAPE:
                    self.running = False
                elif k == pygame.K_F11:
                    self.fullscreen = not self.fullscreen
                    self._make_screen()
                elif k == pygame.K_F1:
                    self.renderer.show_boxes = not self.renderer.show_boxes
                elif k == pygame.K_F2:
                    self.ai_mode = (self.ai_mode + 1) % len(MODES)
                    self.game.mode_index = self.ai_mode
                elif k == pygame.K_F3:
                    self.renderer.show_overlay = not self.renderer.show_overlay
                elif k == pygame.K_F4:
                    self.ai_level = self.ai_level % 10 + 1
                    self.game.set_ai_level(self.ai_level)
                elif k == pygame.K_F5:
                    self.preset_index = (max(self.preset_index, 0) + 1) % len(PRESETS)
                    self.netcfg.copy_from(PRESETS[self.preset_index])
                elif k == pygame.K_F6:
                    self.view_index = (self.view_index + 1) % len(self.game.clients)
                    self.renderer.particles.clear()
                    self.arena_ready = False
                elif k == pygame.K_F8:
                    self.comms = not self.comms
                    self.game.set_comms(self.comms)
                elif k == pygame.K_F7:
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

    def _hud(self, client, ticks):
        names = {}
        for tid, r in client.roster.items():
            names[tid] = f"{r['name']} L{r.get('level') or self.ai_level}" if r["is_ai"] \
                else r["name"]
            if self.remote_bots and r["name"].startswith("Remote"):
                names[tid] = f"{r['name']} L{self.ai_level}"
        return {
            "player_id": client.tank_id,
            "viewing": client.name,
            "names": names,
            "dummy_mode": MODES[self.ai_mode],
            "ai_level": self.ai_level,
            "fps": self.clock.get_fps(),
            "ticks_frame": ticks,
            "seed": self.seed,
            "map_size": self.map_size,
            "netsim": self.netcfg.label(),
            "netsim_on": self.netcfg.active,
            "remote_bots": self.remote_bots,
            "ping": client.ping_ms,
            "corrections": client.corrections,
            "buffer": self._host_buffer(client),
            "comms": self.comms,
            "single": not self.remote_bots,
            "score": client.score,
            "countdown": client.countdown(),
            "banners": [b for b in client.banners if b[1] > client.host_tick_now()],
            "game_over": client.game_over,
            "level_mult": self.game.level_mult(),
        }

    def _host_buffer(self, client):
        for p in self.game.host.peers.values():
            if p.tank_id == client.tank_id:
                return p.buffer
        return None

    def run(self):
        acc = 0.0
        last = time.perf_counter()
        while self.running:
            now = time.perf_counter()
            frame_dt = now - last
            last = now
            acc += min(frame_dt, 0.25)
            self._handle_events()
            if not self.running:
                break

            ticks = 0
            while acc >= config.TICK and ticks < config.MAX_TICKS_PER_FRAME:
                self.game.tick()
                acc -= config.TICK
                ticks += 1
            if ticks == config.MAX_TICKS_PER_FRAME:
                acc = min(acc, config.TICK)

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
            self.clock.tick(config.MAX_FPS)
