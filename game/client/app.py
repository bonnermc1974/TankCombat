"""Main loop and screens.

The simulation runs at a fixed 60 Hz with an accumulator; rendering is decoupled and
interpolated (design doc §3.1). The game always runs through the network code.

Screens: main menu -> game setup (single player / host) -> game; settings; join (server
browser) -> game. In game, Esc (or Start on a pad) opens the in-game menu; in single player it
pauses the game.

Game sessions:
- single: host + player in this process (LocalGame), AI opponents, single-player rules
- host:   LAN host over UDP (LanHost): lobby, discovery, multiplayer rules
- join:   LAN client (LanClient)
"""
import logging
import os
import random
import time

import pygame

import config
from game import diag, highscores
from game.client import tankart, ui
from game.client.gamepad import Gamepads, combine
from game.client.input import KeyboardInput
from game.client.render import Renderer
from game.client.sound import Sounds
from game.content import vehicles
from game.net.discovery import DiscoveryClient
from game.net.lan import LanClient, LanHost, default_name
from game.net.localgame import MODES, LocalGame, bot_input
from game.net.transport import PRESETS, NetSimConfig
from game.settings import MAX_AI, GameSettings
from game.sim import scoring
from game.sim.inputs import InputFrame
from game.version import GAME_VERSION, PROTOCOL_VERSION

log = logging.getLogger("combat.app")

KEY_ACTIONS = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left",
               pygame.K_RIGHT: "right", pygame.K_RETURN: "select", pygame.K_KP_ENTER: "select",
               pygame.K_ESCAPE: "back", pygame.K_BACKSPACE: "backspace"}


def parse_address(text, default_port=config.GAME_PORT):
    host, _, port = text.strip().partition(":")
    return host, int(port) if port else default_port


class App:
    def __init__(self, fullscreen=None, seed=None, map_size=None, netsim=None,
                 remote_bots=False, mode="menu", join=None, name=None, bot_level=None,
                 ai_count=None, ai_level=None, rounds=None, port=None):
        self.settings = GameSettings.load()
        s = self.settings
        if not s.name:
            s.name = default_name()
        # a --windowed launch only lasts for this run; the Settings screen saves the default
        self.fullscreen = s.fullscreen if fullscreen is None else fullscreen
        self.cli = {"seed": seed, "map_size": map_size, "name": name, "ai_count": ai_count,
                    "ai_level": ai_level, "rounds": rounds, "port": port}
        self.netcfg = NetSimConfig()
        if netsim is not None:
            self.netcfg.copy_from(netsim)
        else:
            self.netcfg.copy_from(PRESETS[s.netsim_preset % len(PRESETS)])
        self.remote_bots = remote_bots
        self.mode = mode if mode != "menu" else "single"
        self.join_text = join
        self.bot_level = bot_level
        self.ai_mode = 0
        self.view_index = 0
        self.clock = pygame.time.Clock()
        self.keyboard = KeyboardInput()
        self.gamepads = Gamepads(s)
        self.sounds = Sounds(s)
        self.running = True
        self.game = None
        self.screen_state = "menu"
        self.menu = None
        self.pause_menu = None
        self.browser = None
        self.browser_sel = 0
        self.ip_text = ""
        self.message = ""
        self.from_menu = mode == "menu"
        self.recorded = None            # high-score rank of the current game over
        self.last_count = None
        self._over_since = None
        self._lobby_count, self._lobby_since = 0, 0.0
        self._rates = {"t": time.perf_counter(), "pin": 0, "pout": 0, "bin": 0, "bout": 0,
                       "snap": 0, "vals": {}}
        self._make_screen()
        caption = f"Combat {GAME_VERSION}"
        if mode not in ("menu", "single"):
            caption += f"  [{mode}: {self.player_name}{' (bot)' if bot_level else ''}]"
        pygame.display.set_caption(caption)
        if mode == "menu":
            self.open_main_menu()
        elif mode == "join" and not join:
            self.open_browser()
        else:
            self.new_game()

    # --- helpers --------------------------------------------------------------------------------
    @property
    def player_name(self):
        return self.cli["name"] or self.settings.name

    def _make_screen(self):
        pygame.display.set_icon(tankart.tank_icon(64))
        if self.fullscreen:
            self.screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            self.screen = pygame.display.set_mode(config.WINDOWED_SIZE)
        self.renderer = Renderer(self.screen.get_size())
        self.renderer.show_boxes = self.settings.show_boxes
        self.renderer.show_overlay = self.settings.show_overlay
        self.arena_ready = False

    def _player_input(self):
        if self.bot_level:
            return bot_input(self.bot_level, random.randrange(1 << 30))

        def fn(client, seq):
            if self.pause_menu is not None:
                return InputFrame(seq)          # menu open: the tank sits still
            return combine(self.keyboard.sample(seq), self.gamepads.sample(seq))
        return fn

    def _close_game(self):
        if self.game is not None:
            self.game.close()
            self.game = None
        self.sounds.stop_all()
        self.pause_menu = None

    # --- screens ---------------------------------------------------------------------------------
    def open_main_menu(self):
        self._close_game()
        self.screen_state = "menu"
        self.menu = ui.Menu("COMBAT", [
            ui.Button("Single Player", lambda: self.open_setup("single"),
                      "You against 1-3 AI tanks. Clear them all for a new map."),
            ui.Button("Host Network Game", lambda: self.open_setup("host"),
                      "Others on your network join you; add AI tanks if you like."),
            ui.Button("Join Network Game", self.open_browser,
                      "Find games on your network, or type the host's address."),
            ui.Button("Settings", self.open_settings, "Name, sound, gamepad, display, debug."),
            ui.Spacer(),
            ui.Button("Quit", self.quit),
        ], back=self.quit, subtitle=f"v{GAME_VERSION}")

    def quit(self):
        self.running = False
        return "quit"

    def open_setup(self, mode):
        self.mode = mode
        self.screen_state = "setup"
        self.menu = self._setup_menu(mode)

    def _ai_list(self):
        s = self.settings
        return s.sp_ai if self.mode == "single" else s.host_ai

    def _ai_vehicles(self):
        s = self.settings
        return s.sp_ai_vehicles if self.mode == "single" else s.host_ai_vehicles

    def _set_ai_count(self, n):
        levels, vehs = self._ai_list(), self._ai_vehicles()
        while len(levels) < n:
            levels.append(levels[-1] if levels else 1)
        while len(vehs) < len(levels):
            vehs.append(vehs[-1] if vehs else vehicles.DEFAULT)
        del levels[n:]
        del vehs[n:]
        index = self.menu.index
        self.menu = self._setup_menu(self.mode)
        self.menu.index = index

    def _set_progressive(self, on):
        self.settings.sp_progressive = bool(on)
        index = self.menu.index
        self.menu = self._setup_menu(self.mode)
        self.menu.index = index

    def _setup_menu(self, mode):
        s = self.settings
        single = mode == "single"
        levels = self._ai_list()
        vehs = self._ai_vehicles()
        while len(vehs) < len(levels):
            vehs.append(vehicles.DEFAULT)
        sizes = [(k, k.capitalize()) for k in config.MAP_SIZE_ORDER]
        vehicle_opts = [(vid, vehicles.get(vid).name) for vid in vehicles.ORDER]

        def set_attr(name):
            return lambda v: setattr(s, name, v)

        items = [
            ui.Choice("Game type", [("tank_combat", "Tank Combat")],
                      lambda: s.game_type, set_attr("game_type"),
                      "More game types later."),
            ui.Choice("Your vehicle", vehicle_opts, lambda: s.vehicle, set_attr("vehicle"),
                      "Small: fast, fragile.  Large: armored, slow turret.  "
                      "Tank Destroyer: no turret, huge gun."),
            ui.Choice("Map size", sizes, lambda: s.map_size, set_attr("map_size")),
            ui.TextField("Map seed", lambda: s.seed_text, set_attr("seed_text"), 9,
                         "0123456789", "Random",
                         "Type a number to replay a map, Backspace for random."),
            ui.Number("Reload time", lambda: s.reload_s, set_attr("reload_s"),
                      config.RELOAD_RANGE_S[0], config.RELOAD_RANGE_S[1], 0.1, "{:.1f} s",
                      "Applies to every tank. Slower reloads score more points."),
        ]
        if not single:
            items.append(ui.Number("Rounds to win", lambda: s.rounds_to_win,
                                   set_attr("rounds_to_win"), 1, 15))
        lo, hi = (1, MAX_AI) if single else (0, 2)
        items.append(ui.Number("AI tanks", lambda: len(levels), self._set_ai_count, lo, hi,
                               help_text="Each AI tank gets its own level below."))
        prog = single and s.sp_progressive
        if single:
            items.append(ui.Toggle("Progressive levels", lambda: s.sp_progressive,
                                   self._set_progressive,
                                   "On: every AI tank starts at level 1 and goes up one level "
                                   "each round (to 10). Off: the levels below, every round."))
        columns = (0.30, 0.52, 0.80) if single else (0.30, 0.52)
        if levels:
            titles = ["Level", "Vehicle"] + (["Points per kill"] if single else [])
            items.append(ui.TableHeader("", titles, columns))
        for i in range(len(levels)):
            def get(i=i):
                return levels[i]

            def put(v, i=i):
                levels[i] = int(v)

            def get_v(i=i):
                return vehs[i]

            def put_v(v, i=i):
                vehs[i] = v

            def points(i=i):
                mult = vehicles.get(vehs[i]).points_mult * vehicles.get(s.vehicle).driver_mult
                lv = 1 if prog else levels[i]
                v = scoring.kill_value(lv, s.comms, s.reload_s, len(levels), mult)
                return f"{v:,}" + (" and up" if prog else "")
            if prog:
                level_cell = ui.Label("Level", value_fn=lambda: "1, +1 a round")
            else:
                level_cell = ui.Number("Level", get, put, 1, 10,
                                       help_text="Left/Right: level (1 slow and inaccurate, "
                                                 "10 fast and deadly).")
            cells = [level_cell,
                     ui.Choice("Vehicle", vehicle_opts, get_v, put_v,
                               "Left/Right: tank type (Small / Medium / Large / Tank "
                               "Destroyer).")]
            if single:
                cells.append(ui.Label("Points", value_fn=points))
            items.append(ui.Row(f"   AI {i + 1}", cells, columns))
        if levels:
            items.append(ui.Toggle("AI communication", lambda: s.comms, set_attr("comms"),
                                   "AI tanks share sightings and hunt as a pack (+25% points)."))
        items += [ui.Spacer(),
                  ui.Button("Start" if single else "Open lobby", self.start_from_setup),
                  ui.Button("Back", self._back_to_menu)]
        title = "SINGLE PLAYER" if single else "HOST NETWORK GAME"
        sub = "" if single else f"Others join from 'Join Network Game'. You play as " \
                                f"{self.player_name}."
        return ui.Menu(title, items, back=self._back_to_menu, subtitle=sub)

    def _back_to_menu(self):
        self.settings.save()
        self.open_main_menu()
        return "back"

    def start_from_setup(self):
        self.settings.save()
        self.new_game()
        return "started"

    def open_settings(self):
        s = self.settings
        self.screen_state = "settings"

        def set_attr(name):
            return lambda v: setattr(s, name, v)

        def set_fullscreen(v):
            s.fullscreen = self.fullscreen = v
            self._make_screen()

        def set_preset(i):
            s.netsim_preset = i
            self.netcfg.copy_from(PRESETS[i])

        def pads():
            names = self.gamepads.connected
            return ", ".join(names) if names else "none connected"

        self.menu = ui.Menu("SETTINGS", [
            ui.TextField("Player name", lambda: s.name, set_attr("name"), 16,
                         help_text="Shown to other players and in the high scores."),
            ui.Choice("Your vehicle", [(vid, vehicles.get(vid).name) for vid in vehicles.ORDER],
                      lambda: s.vehicle, set_attr("vehicle"),
                      "The tank you drive, also when joining a network game."),
            ui.Toggle("Fullscreen", lambda: s.fullscreen, set_fullscreen, "F11 in game too."),
            ui.Number("Master volume", lambda: s.master_volume, set_attr("master_volume"),
                      0, 100, 10, "{}%"),
            ui.Number("Effects volume", lambda: s.sfx_volume, set_attr("sfx_volume"),
                      0, 100, 10, "{}%"),
            ui.Number("Engine volume", lambda: s.engine_volume, set_attr("engine_volume"),
                      0, 100, 10, "{}%"),
            ui.Spacer(),
            ui.Label("Gamepad", value_fn=pads),
            ui.Toggle("Use gamepad", lambda: s.gamepad_enabled, set_attr("gamepad_enabled")),
            ui.Choice("Drive with", [("stick", "Left stick"), ("triggers", "Triggers (RT/LT)")],
                      lambda: s.gamepad_drive, set_attr("gamepad_drive"),
                      "The left stick or D-pad always steers."),
            ui.Choice("Fire button", [("A", "A"), ("RB", "RB"), ("RT", "RT")],
                      lambda: s.gamepad_fire, set_attr("gamepad_fire"),
                      "RT can't fire when triggers drive; A is used then."),
            ui.Number("Stick dead zone", lambda: s.gamepad_deadzone,
                      set_attr("gamepad_deadzone"), 5, 60, 5, "{}%"),
            ui.Spacer(),
            ui.Number("Game port", lambda: s.game_port, set_attr("game_port"), 1024, 65000, 1,
                      help_text="The host's UDP port (default 41971). Discovery uses 41970."),
            ui.Choice("Network simulator", [(i, p.name) for i, p in enumerate(PRESETS)],
                      lambda: s.netsim_preset, set_preset,
                      "Debug: fake latency and packet loss on every connection (F5 in game)."),
            ui.Toggle("Debug overlay", lambda: s.show_overlay, set_attr("show_overlay"),
                      "F3 in game."),
            ui.Toggle("Collision boxes", lambda: s.show_boxes, set_attr("show_boxes"),
                      "F1 in game."),
            ui.Spacer(),
            ui.Button("Back", self._settings_back),
        ], back=self._settings_back)

    def _settings_back(self):
        s = self.settings
        s.save()
        self.renderer.show_overlay = s.show_overlay
        self.renderer.show_boxes = s.show_boxes
        self.open_main_menu()
        return "back"

    def open_browser(self):
        self._close_game()
        if self.browser is None:
            self.browser = DiscoveryClient(time.perf_counter)
        self.screen_state = "browser"
        self.message = ""
        return "browser"

    def _pause(self):
        single = self.mode == "single"
        items = [ui.Button("Resume", self._resume)]
        if single and not self.remote_bots:
            items.append(ui.Button("Restart", self._restart))
        items += [ui.Button("Leave game", self._leave), ui.Button("Quit", self.quit)]
        self.pause_menu = ui.Menu("PAUSED" if single else "MENU", items, back=self._resume,
                                  subtitle="" if single else "The game keeps running.")

    def _resume(self):
        self.pause_menu = None
        return "resumed"

    def _restart(self):
        self.new_game()
        return "restarted"

    def _leave(self):
        self._close_game()
        if self.from_menu:
            self.open_main_menu()
        else:
            self.running = False
        return "left"

    def new_game(self):
        clock = time.perf_counter
        s = self.settings
        self._close_game()
        seed = self.cli["seed"] or s.seed() or random.randrange(1, 1_000_000)
        size = self.cli["map_size"] or s.map_size
        name = self.player_name
        if self.mode == "host":
            levels = list(s.host_ai) if self.from_menu else \
                [self.cli["ai_level"] or 3] * (self.cli["ai_count"] or 0)
            vehs = list(s.host_ai_vehicles) if self.from_menu else None
            self.game = LanHost(name, seed, size, self.netcfg, clock, self._player_input(),
                                ai_levels=levels, comms=s.comms, vehicle=s.vehicle,
                                ai_vehicles=vehs,
                                rounds_to_win=self.cli["rounds"] or s.rounds_to_win,
                                reload_s=s.reload_s, port=self.cli["port"] or s.game_port)
        elif self.mode == "join":
            self.game = LanClient(parse_address(self.join_text,
                                                self.cli["port"] or s.game_port),
                                  name, self.netcfg, clock, self._player_input(),
                                  vehicle=s.vehicle)
        else:
            progressive = False
            if self.from_menu or self.cli["ai_count"] is None and self.cli["ai_level"] is None:
                levels, vehs = list(s.sp_ai), list(s.sp_ai_vehicles)
                progressive = s.sp_progressive and not self.remote_bots
            else:
                levels = [self.cli["ai_level"] or 1] * (self.cli["ai_count"] or 3)
                vehs = None
            self.game = LocalGame(seed, size, self.netcfg, clock, remote_bots=self.remote_bots,
                                  ai_levels=levels, player_input=self._player_input(),
                                  comms=s.comms, reload_s=s.reload_s, name=name,
                                  vehicle=s.vehicle, ai_vehicles=vehs,
                                  progressive=progressive)
        self.game.mode_index = self.ai_mode
        self.screen_state = "game"
        self.map_version = -1
        self.view_index = 0
        self.arena_ready = False
        self.recorded = None
        self.last_count = None
        self.renderer.particles.clear()

    @property
    def viewed(self):
        return self.game.clients[self.view_index % len(self.game.clients)]

    # --- input -----------------------------------------------------------------------------------
    def _handle_events(self, dt):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.running = False
            elif self.gamepads.handle_event(e):
                pass
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_F11:
                    self.fullscreen = not self.fullscreen
                    self._make_screen()
                elif e.key in (pygame.K_F12, pygame.K_PRINTSCREEN):
                    self._screenshot()
                elif self.screen_state == "browser":
                    self._browser_key(e)
                elif self.screen_state in ("menu", "setup", "settings"):
                    self._menu_key(self.menu, e)
                elif self.pause_menu is not None:
                    self._menu_key(self.pause_menu, e)
                else:
                    self._game_key(e)
            elif e.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN):
                menu = self.menu if self.screen_state in ("menu", "setup", "settings") \
                    else self.pause_menu
                if menu is not None and (self.screen_state != "game" or self.pause_menu):
                    if menu.mouse(e) not in (None, "moved"):
                        self.sounds.ui()
        for action in self.gamepads.menu_actions(dt):
            self._pad_action(action)

    def _menu_key(self, menu, e):
        action = KEY_ACTIONS.get(e.key)
        if action is None and e.unicode and isinstance(menu.current, ui.TextField):
            action = ("char", e.unicode)
        if action is None:
            return
        if menu.handle(action) is not None:
            self.sounds.ui()

    def _pad_action(self, action):
        if self.screen_state in ("menu", "setup", "settings"):
            if action == "start":
                action = "select"
            if self.menu.handle(action) is not None:
                self.sounds.ui()
        elif self.screen_state == "browser":
            key = {"up": pygame.K_UP, "down": pygame.K_DOWN, "select": pygame.K_RETURN,
                   "back": pygame.K_ESCAPE, "left": pygame.K_LEFT,
                   "right": pygame.K_RIGHT}.get(action)
            if key is not None:
                self._browser_key(pygame.event.Event(pygame.KEYDOWN, key=key, unicode=""))
        elif self.screen_state == "game":
            if self.pause_menu is not None:
                if action == "start":
                    action = "back"
                if action in ("up", "down", "select", "back"):
                    self.pause_menu.handle(action)
                    self.sounds.ui()
            elif action == "start":
                self._pause()
            elif action == "select" and self._game_over_or_results():
                self._confirm()
            elif action in ("left", "right") and self._in_lobby():
                self._cycle_vehicle(1 if action == "right" else -1)

    def _in_lobby(self):
        g = self.game
        return g is not None and self.mode in ("host", "join") and \
            g.player.match == "lobby" and g.player.tank_id is not None

    def _cycle_vehicle(self, step):
        """Lobby: Left/Right picks your tank; remembered for next time."""
        order = vehicles.ORDER
        i = order.index(vehicles.valid(self.settings.vehicle))
        self.settings.vehicle = order[(i + step) % len(order)]
        self.settings.save()
        self.game.player.change_vehicle(self.settings.vehicle)
        self.sounds.ui()

    def _game_over_or_results(self):
        g = self.game
        if g is None:
            return False
        c = g.player
        return bool(c.game_over) or c.match in ("over", "abandoned") or \
            (self.mode == "host" and g.rules.state == "lobby")

    def _confirm(self):
        """Enter / A on the game-over and results screens, and to start from the lobby."""
        g = self.game
        if self.mode == "single" and g.player.game_over:
            self.new_game()
        elif self.mode == "host":
            if g.rules.state == "over" or g.host.state == "abandoned":
                g.back_to_lobby()
            elif g.rules.state == "lobby":
                g.start()

    def _browser_key(self, e):
        k = e.key
        games = self.browser.games()
        if k == pygame.K_ESCAPE:
            if self.from_menu:
                self.open_main_menu()
            else:
                self.running = False
        elif k == pygame.K_UP:
            self.browser_sel = max(0, self.browser_sel - 1)
        elif k == pygame.K_DOWN:
            self.browser_sel = min(max(0, len(games) - 1), self.browser_sel + 1)
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.ip_text:
                self.join_text = self.ip_text
                self.mode = "join"
                self.new_game()
            elif games:
                addr, info = games[min(self.browser_sel, len(games) - 1)]
                if not self._compatible(info):
                    self.message = f"Version {info.get('version')} required"
                elif info.get("state") != "lobby":
                    self.message = "That match is already running"
                else:
                    self.join_text = f"{addr[0]}:{addr[1]}"
                    self.mode = "join"
                    self.new_game()
        elif k in (pygame.K_LEFT, pygame.K_RIGHT):
            order = vehicles.ORDER
            i = order.index(vehicles.valid(self.settings.vehicle))
            self.settings.vehicle = order[(i + (1 if k == pygame.K_RIGHT else -1)) % len(order)]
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
            self._pause()
        elif k == pygame.K_F1:
            self.renderer.show_boxes = not self.renderer.show_boxes
        elif k == pygame.K_F3:
            self.renderer.show_overlay = not self.renderer.show_overlay
        elif k == pygame.K_F5:
            s = self.settings
            s.netsim_preset = (s.netsim_preset + 1) % len(PRESETS)
            self.netcfg.copy_from(PRESETS[s.netsim_preset])
        elif k == pygame.K_F6:
            self.view_index = (self.view_index + 1) % len(g.clients)
            self.renderer.particles.clear()
            self.arena_ready = False
        elif g.host is not None and k == pygame.K_F2:
            self.ai_mode = (self.ai_mode + 1) % len(MODES)
            g.mode_index = self.ai_mode
        elif g.host is not None and k == pygame.K_F4:
            g.set_ai_level(g.ai_level % 10 + 1)
        elif g.host is not None and k == pygame.K_F8:
            g.set_comms(not g.comms)
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._confirm()
        elif k in (pygame.K_LEFT, pygame.K_RIGHT) and self._in_lobby():
            self._cycle_vehicle(1 if k == pygame.K_RIGHT else -1)
        elif self.mode == "single":
            if k == pygame.K_F7:
                self.remote_bots = not self.remote_bots
                self.new_game()
            elif k == pygame.K_r:
                self.new_game()
            elif k == pygame.K_n:
                self.cli["seed"] = random.randrange(1, 1_000_000)
                self.new_game()
            elif k == pygame.K_m:
                order = config.MAP_SIZE_ORDER
                cur = self.cli["map_size"] or self.settings.map_size
                self.cli["map_size"] = order[(order.index(cur) + 1) % len(order)]
                self.new_game()

    # --- HUD -------------------------------------------------------------------------------------
    def _net_rates(self, client):
        """Packets/bytes per second for the debug overlay (refreshed once a second)."""
        r = self._rates
        now = time.perf_counter()
        t = client.transport
        if now - r["t"] >= 1.0:
            span = now - r["t"]
            r["vals"] = {
                "pkts_in": (getattr(t, "packets_in", 0) - r["pin"]) / span,
                "pkts_out": (getattr(t, "sent", 0) - r["pout"]) / span,
                "kb_in": (getattr(t, "bytes_in", 0) - r["bin"]) / span / 1024,
                "kb_out": (getattr(t, "bytes_out", 0) - r["bout"]) / span / 1024,
                "snaps": (client.snapshots_in - r["snap"]) / span,
            }
            r.update(t=now, pin=getattr(t, "packets_in", 0), pout=getattr(t, "sent", 0),
                     bin=getattr(t, "bytes_in", 0), bout=getattr(t, "bytes_out", 0),
                     snap=client.snapshots_in)
        return r["vals"]

    def _hud(self, client, ticks):
        g = self.game
        names = {}
        for tid, r in client.roster.items():
            names[tid] = f"{r['name']} L{r.get('level') or g.ai_level}" if r["is_ai"] \
                else r["name"]
            if self.remote_bots and r["name"].startswith("Remote"):
                names[tid] = f"{r['name']} L{g.ai_level}"
        now = client.clock()
        lan = self.mode != "single"
        peers = []
        if g.host is not None:
            for p in g.host.peers.values():
                if p.joined:
                    peers.append(f"{p.name[:10]}: {'ok' if p.connected else 'LOST'} buf "
                                 f"{p.buffer} starved {p.starved} skipped {p.skipped}")
        snap_age = None
        if client.snapshots and client.offset is not None:
            snap_age = (client.host_tick_now() - client.snapshots[-1]["tick"]) * 1000 / 60
        return {
            "player_id": client.tank_id,
            "viewing": client.name,
            "names": names,
            "dummy_mode": MODES[self.ai_mode],
            "ai_level": g.ai_level,
            "fps": self.clock.get_fps(),
            "ticks_frame": ticks,
            "seed": client.seed,
            "map_size": client.size_name,
            "netsim": self.netcfg.label(),
            "netsim_on": self.netcfg.active,
            "remote_bots": self.remote_bots,
            "ping": client.ping_ms,
            "net_rtt": None if client.net_rtt is None else client.net_rtt * 1000,
            "corrections": client.corrections,
            "buffer": self._host_buffer(client),
            "comms": g.comms,
            "single": self.mode == "single" and not self.remote_bots,
            "score": client.score,
            "countdown": client.countdown(),
            "banners": [b for b in client.banners if b[1] > client.host_tick_now()],
            "game_over": client.game_over,
            "high_score_rank": self.recorded,
            "level_mult": g.level_mult(),
            "net": {"rates": self._net_rates(client), "snap_age": snap_age,
                    "pending": len(client.pending), "peers": peers,
                    "interp_ms": config.INTERP_DELAY_TICKS * 1000 / 60},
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
            "pad": bool(self.gamepads.first()),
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

    def _record_high_score(self, client):
        """Single player: once per game over, try the top-10 table."""
        go = client.game_over
        if not go or self.recorded is not None or self.mode != "single" or self.remote_bots:
            return
        text = highscores.summary_text(go.get("ai_levels", []), go.get("comms"),
                                       go.get("reload_s", config.DEFAULT_RELOAD_S),
                                       client.size_name or "", go.get("vehicle"),
                                       go.get("ai_vehicles"), go.get("progressive", False))
        rank = highscores.add(self.player_name, go["score"], go["kills"], go["rounds"], text) \
            if go["score"] > 0 else None
        self.recorded = rank or 0

    def _countdown_sounds(self, client):
        cd = client.countdown()
        n = int(cd) + 1 if cd > 0 else 0
        if self.last_count is not None and n != self.last_count:
            if n > 0:
                self.sounds.play("beep")
            elif self.last_count > 0:
                self.sounds.play("horn")
        self.last_count = n

    # --- loop ------------------------------------------------------------------------------------
    def _net_stats(self):
        g = self.game
        if g is None:
            return f"screen {self.screen_state}"
        parts = []
        if g.host is not None and self.mode != "single":
            parts.append(g.host.stats())
        parts += [c.stats() for c in g.clients[:1]]
        return " | ".join(parts)

    def _screenshot(self):
        """Save the last drawn frame as a PNG in Pictures\\Combat (works in fullscreen,
        where Print Screen often captures nothing)."""
        folder = os.path.join(os.path.expanduser("~"), "Pictures", "Combat")
        try:
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, time.strftime("combat-%Y%m%d-%H%M%S.png"))
            n = 2
            while os.path.exists(path):
                path = path[:-4].rsplit("_", 1)[0] + f"_{n}.png"
                n += 1
            pygame.image.save(self.screen, path)
            log.info("screenshot saved: %s", path)
            self.toast = ("Screenshot saved to Pictures\\Combat", time.perf_counter() + 3.0)
        except (OSError, pygame.error) as err:
            log.warning("screenshot failed: %s", err)
            self.toast = (f"Screenshot failed: {err}", time.perf_counter() + 3.0)

    def _flip(self):
        toast = getattr(self, "toast", None)
        if toast and time.perf_counter() < toast[1]:
            self.renderer.draw_toast(self.screen, toast[0])
        pygame.display.flip()

    def _draw_menu_screen(self):
        extra = None
        if self.screen_state == "menu":
            extra = ("high scores", highscores.load())
        elif self.screen_state == "settings":
            extra = ("pads", self.gamepads.connected)
        self.renderer.draw_menu_screen(self.screen, self.menu, extra)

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
                self._handle_events(frame_dt)
                if not self.running:
                    break
                if self.screen_state in ("menu", "setup", "settings"):
                    acc = 0.0
                    self._draw_menu_screen()
                    self._flip()
                    self.clock.tick(60)
                    continue
                if self.screen_state == "browser":
                    acc = 0.0
                    self.browser.poll()
                    self.renderer.draw_browser(self.screen, self.browser.games(),
                                               self.browser_sel, self.ip_text, self.message,
                                               self._compatible,
                                               vehicles.get(self.settings.vehicle).name)
                    self._flip()
                    self.clock.tick(60)
                    continue

                # single player pauses while the menu is open; network games keep running
                frozen = self.pause_menu is not None and self.mode == "single" and \
                    not self.remote_bots
                ticks = 0
                if self.mode == "host" and self.bot_level:
                    self._bot_host_flow(now)    # nobody at the keyboard to press Enter
                t0 = time.perf_counter()
                if not frozen:
                    acc += min(frame_dt, 0.25)
                    while acc >= config.TICK and ticks < config.MAX_TICKS_PER_FRAME:
                        self.game.tick()
                        acc -= config.TICK
                        ticks += 1
                    if ticks == config.MAX_TICKS_PER_FRAME:
                        acc = min(acc, config.TICK)
                t1 = time.perf_counter()

                client = self.viewed
                world, events = client.view() if not frozen else (client.view_world, [])
                if world is None or not client.snapshots:
                    self.renderer.draw_waiting(self.screen, client)
                    self.sounds.update_engines(None, None, active=False)
                else:
                    if not self.arena_ready or self.map_version != client.map_version:
                        self.renderer.set_world(world, client.seed)
                        self.arena_ready = True
                        self.map_version = client.map_version
                    self.renderer.handle_events(events)
                    self.sounds.handle_events(world, events, client.tank_id)
                    self.sounds.update_engines(world, client.tank_id, active=not frozen)
                    self._countdown_sounds(client)
                    self._record_high_score(client)
                    self.renderer.draw(self.screen, world, acc / config.TICK, frame_dt,
                                       self._hud(client, ticks))
                    if self.pause_menu is not None:
                        self.renderer.draw_pause(self.screen, self.pause_menu)
                self._flip()
                stats.frame(now, frame_dt, ticks, t1 - t0, time.perf_counter() - t1,
                            self._net_stats)
                self.clock.tick(config.MAX_FPS)
        except Exception:
            diag.log.critical("crash in the main loop", exc_info=True)
            raise
        finally:
            self.settings.save()
            self._close_game()
            if self.browser is not None:
                self.browser.close()
