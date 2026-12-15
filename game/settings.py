"""Player settings, remembered between runs in <data dir>/settings.json (design doc §11, §5.2).

Holds both the Settings screen values and the last game setup, so every setup screen opens
with what was used last time.
"""
from dataclasses import asdict, dataclass, field, fields
import json
import os

import config
from game import storage
from game.content import vehicles

MAX_AI = 3


@dataclass
class GameSettings:
    # player
    name: str = ""
    vehicle: str = "mbt"
    # display
    fullscreen: bool = config.FULLSCREEN
    # sound (0..100)
    master_volume: int = 80
    sfx_volume: int = 100
    engine_volume: int = 70
    # gamepad
    gamepad_enabled: bool = True
    gamepad_deadzone: int = 25          # percent of stick travel ignored
    gamepad_fire: str = "A"             # A / RB / RT
    gamepad_drive: str = "stick"        # stick: up/down drives;  triggers: RT forward, LT back
    # network
    game_port: int = config.GAME_PORT
    # debug
    netsim_preset: int = 0
    show_overlay: bool = False
    show_boxes: bool = False
    # last game setup
    game_type: str = "tank_combat"
    map_size: str = config.DEFAULT_MAP_SIZE
    seed_text: str = ""                 # empty = random
    reload_s: float = config.DEFAULT_RELOAD_S
    rounds_to_win: int = config.DEFAULT_ROUNDS_TO_WIN
    comms: bool = False
    sp_ai: list = field(default_factory=lambda: [1, 1, 1])   # single player: level per AI tank
    sp_progressive: bool = True         # single player: AI starts at level 1, +1 each round
    host_ai: list = field(default_factory=list)              # host: level per AI tank
    sp_ai_vehicles: list = field(default_factory=lambda: ["mbt", "mbt", "mbt"])
    host_ai_vehicles: list = field(default_factory=list)     # vehicle id per AI tank

    @classmethod
    def path(cls):
        return os.path.join(storage.data_dir(), "settings.json")

    @classmethod
    def load(cls):
        s = cls()
        try:
            with open(cls.path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return s
        known = {f.name for f in fields(cls)}
        for k, v in data.items():
            if k in known and type(v) is type(getattr(s, k)):
                setattr(s, k, v)
        s.clamp()
        return s

    def clamp(self):
        self.sp_ai = [max(1, min(10, int(v))) for v in self.sp_ai][:MAX_AI] or [1]
        self.host_ai = [max(1, min(10, int(v))) for v in self.host_ai][:2]
        self.vehicle = vehicles.valid(self.vehicle)
        for levels, name in ((self.sp_ai, "sp_ai_vehicles"), (self.host_ai, "host_ai_vehicles")):
            have = [vehicles.valid(v) for v in getattr(self, name)]
            setattr(self, name, (have + [vehicles.DEFAULT] * len(levels))[:len(levels)])
        self.reload_s = round(max(config.RELOAD_RANGE_S[0],
                                  min(config.RELOAD_RANGE_S[1], self.reload_s)), 1)
        self.rounds_to_win = max(1, min(15, self.rounds_to_win))
        if self.map_size not in config.MAP_SIZES:
            self.map_size = config.DEFAULT_MAP_SIZE
        for k in ("master_volume", "sfx_volume", "engine_volume"):
            setattr(self, k, max(0, min(100, getattr(self, k))))
        self.gamepad_deadzone = max(5, min(60, self.gamepad_deadzone))

    def save(self):
        self.clamp()
        try:
            with open(self.path(), "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, indent=1)
        except OSError:
            pass

    def seed(self):
        """The typed seed as a number, or None for random."""
        text = self.seed_text.strip()
        return int(text) if text.isdigit() else None
