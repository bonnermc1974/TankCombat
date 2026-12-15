"""Gamepads (design doc §6.2): Xbox-style controllers, plugged in or out at any time.

Uses SDL's GameController layer when available (pygame-ce: pygame._sdl2.controller), which gives
every supported pad the same Xbox layout on Windows and Linux. Otherwise falls back to the raw
joystick API with the usual XInput axis numbering.

Driving (settings): left stick turns the hull; drive with the stick (up/down) or the triggers
(RT forward, LT reverse); D-pad up/down also drives. Turret: right stick left/right or D-pad
left/right. Fire: A, RB or RT. Menus: D-pad / stick, A select, B back, Start.
"""
import pygame

from game.sim.inputs import InputFrame

try:
    from pygame._sdl2 import controller as sdl_controller
except ImportError:                     # classic pygame without the controller module
    sdl_controller = None

AXIS_MAX = 32767.0


class _Pad:
    """Uniform reading of one pad: sticks -1..1, triggers 0..1, named buttons."""

    def __init__(self, device_index):
        self.ctrl = None
        self.joy = None
        if sdl_controller is not None and sdl_controller.is_controller(device_index):
            self.ctrl = sdl_controller.Controller(device_index)
            self.name = self.ctrl.name
            self.instance_id = self.ctrl.as_joystick().get_instance_id()
        else:
            self.joy = pygame.joystick.Joystick(device_index)
            self.joy.init()
            self.name = self.joy.get_name()
            self.instance_id = self.joy.get_instance_id()

    def axis(self, name):
        if self.ctrl is not None:
            code = {"lx": pygame.CONTROLLER_AXIS_LEFTX, "ly": pygame.CONTROLLER_AXIS_LEFTY,
                    "rx": pygame.CONTROLLER_AXIS_RIGHTX,
                    "lt": pygame.CONTROLLER_AXIS_TRIGGERLEFT,
                    "rt": pygame.CONTROLLER_AXIS_TRIGGERRIGHT}[name]
            return max(-1.0, self.ctrl.get_axis(code) / AXIS_MAX)
        j = self.joy
        idx = {"lx": 0, "ly": 1, "rx": 2, "lt": 4, "rt": 5}[name]
        if idx >= j.get_numaxes():
            return 0.0
        v = j.get_axis(idx)
        return (v + 1) / 2 if name in ("lt", "rt") else v     # raw triggers rest at -1

    def button(self, name):
        if self.ctrl is not None:
            code = {"a": pygame.CONTROLLER_BUTTON_A, "b": pygame.CONTROLLER_BUTTON_B,
                    "rb": pygame.CONTROLLER_BUTTON_RIGHTSHOULDER,
                    "start": pygame.CONTROLLER_BUTTON_START,
                    "up": pygame.CONTROLLER_BUTTON_DPAD_UP,
                    "down": pygame.CONTROLLER_BUTTON_DPAD_DOWN,
                    "left": pygame.CONTROLLER_BUTTON_DPAD_LEFT,
                    "right": pygame.CONTROLLER_BUTTON_DPAD_RIGHT}[name]
            return bool(self.ctrl.get_button(code))
        j = self.joy
        if name in ("up", "down", "left", "right"):
            if j.get_numhats() == 0:
                return False
            hx, hy = j.get_hat(0)
            return {"up": hy > 0, "down": hy < 0, "left": hx < 0, "right": hx > 0}[name]
        idx = {"a": 0, "b": 1, "rb": 5, "start": 7}[name]
        return idx < j.get_numbuttons() and bool(j.get_button(idx))

    def close(self):
        try:
            if self.ctrl is not None:
                self.ctrl.quit()
            elif self.joy is not None:
                self.joy.quit()
        except pygame.error:
            pass


def frame_from(pad, settings, tick=0):
    """The InputFrame a pad's current state means, given the gamepad settings."""
    dz = settings.gamepad_deadzone / 100
    lx, ly = pad.axis("lx"), pad.axis("ly")
    turn = (1 if lx > dz else 0) - (1 if lx < -dz else 0)
    rx = pad.axis("rx")
    traverse = (1 if rx > dz or pad.button("right") else 0) - \
        (1 if rx < -dz or pad.button("left") else 0)
    if settings.gamepad_drive == "triggers":
        throttle = (1 if pad.axis("rt") > 0.3 else 0) - (1 if pad.axis("lt") > 0.3 else 0)
    else:
        throttle = (1 if ly < -dz else 0) - (1 if ly > dz else 0)
    throttle += (1 if pad.button("up") else 0) - (1 if pad.button("down") else 0)
    throttle = max(-1, min(1, throttle))
    fire_with = settings.gamepad_fire
    if fire_with == "RT" and settings.gamepad_drive == "triggers":
        fire_with = "A"                     # RT already drives
    fire = {"A": pad.button("a"), "RB": pad.button("rb"),
            "RT": pad.axis("rt") > 0.5}.get(fire_with, pad.button("a"))
    return InputFrame(tick, throttle, max(-1, min(1, turn)), bool(fire),
                      max(-1, min(1, traverse)))


class Gamepads:
    MENU_REPEAT_S = 0.18

    def __init__(self, settings):
        self.settings = settings
        self.pads = {}                  # instance id -> _Pad
        self._held = {}
        self._repeat = 0.0
        try:
            pygame.joystick.init()
            if sdl_controller is not None:
                sdl_controller.init()
        except pygame.error:
            pass

    @property
    def connected(self):
        return [p.name for p in self.pads.values()]

    def handle_event(self, e):
        """Track plugging in/out. Returns True if the event was about pads."""
        added = getattr(pygame, "CONTROLLERDEVICEADDED", -1)
        removed = getattr(pygame, "CONTROLLERDEVICEREMOVED", -1)
        if e.type in (pygame.JOYDEVICEADDED, added):
            try:
                pad = _Pad(e.device_index)
            except (pygame.error, AttributeError):
                return True
            if pad.instance_id in self.pads:    # reported twice (joystick + controller)
                pad.close()
            else:
                self.pads[pad.instance_id] = pad
            return True
        if e.type in (pygame.JOYDEVICEREMOVED, removed):
            pad = self.pads.pop(getattr(e, "instance_id", None), None)
            if pad is not None:
                pad.close()
            return True
        return False

    def first(self):
        if not self.settings.gamepad_enabled or not self.pads:
            return None
        return next(iter(self.pads.values()))

    def sample(self, tick):
        pad = self.first()
        return None if pad is None else frame_from(pad, self.settings, tick)

    def menu_actions(self, dt):
        """Menu navigation from the pad: D-pad/stick with key-repeat, A, B, Start."""
        pad = self.first()
        if pad is None:
            return []
        out = []
        dz = 0.5
        state = {
            "up": pad.button("up") or pad.axis("ly") < -dz,
            "down": pad.button("down") or pad.axis("ly") > dz,
            "left": pad.button("left") or pad.axis("lx") < -dz,
            "right": pad.button("right") or pad.axis("lx") > dz,
            "select": pad.button("a"), "back": pad.button("b"), "start": pad.button("start"),
        }
        self._repeat -= dt
        for name, down in state.items():
            was = self._held.get(name, False)
            if down and not was:
                out.append(name)
                if name in ("up", "down", "left", "right"):
                    self._repeat = 0.4
            elif down and was and name in ("up", "down", "left", "right") and self._repeat <= 0:
                out.append(name)
                self._repeat = self.MENU_REPEAT_S
            self._held[name] = down
        return out


def combine(a, b):
    """Keyboard and gamepad together: whichever is pressed counts."""
    if b is None:
        return a
    return InputFrame(a.tick, max(-1, min(1, a.throttle + b.throttle)),
                      max(-1, min(1, a.turn + b.turn)), a.fire or b.fire,
                      max(-1, min(1, a.traverse + b.traverse)))
