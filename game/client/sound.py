"""Synthesized sound (design doc §11). No sound files: everything is generated at startup.

- Engine: an idle hum when stopped, a louder rumble with track clatter when driving; turning in
  place plays the driving sound at half volume. Each tank has its own engine; other tanks are
  quieter, fade with distance and are panned left/right by position.
- One-shots: "pow" (fire), "boom" (tank destroyed), thud (shell hits a wall), crack (shells
  cancel), countdown beeps and the start horn, menu clicks.
"""
from array import array
import math
import random

import pygame

RATE = 22050


def _to_sound(samples, gain=1.0):
    """Mono float samples (-1..1) -> stereo 16-bit pygame Sound."""
    buf = array("h")
    peak = max(1e-6, max(abs(s) for s in samples))
    k = 32000 * gain / peak
    for s in samples:
        v = int(s * k)
        buf.append(v)
        buf.append(v)
    return pygame.mixer.Sound(buffer=buf.tobytes())


def _lowpass(samples, alpha):
    out, y = [], 0.0
    for s in samples:
        y += alpha * (s - y)
        out.append(y)
    return out


def _env(n, attack, decay_power=1.0):
    a = max(1, int(attack * RATE))
    return [min(1.0, i / a) * (1 - i / n) ** decay_power for i in range(n)]


def _engine(base_hz, firing_hz, noise, clatter, seconds=1.0, seed=1):
    """A seamless loop: whole-number frequencies over a whole-second loop."""
    rng = random.Random(seed)
    n = int(RATE * seconds)
    raw = [rng.uniform(-1, 1) for _ in range(n)]
    rumble = _lowpass(_lowpass(raw, 0.04), 0.08)
    out = []
    for i in range(n):
        t = i / RATE
        tone = (math.sin(math.tau * base_hz * t) + 0.6 * math.sin(math.tau * 2 * base_hz * t)
                + 0.3 * math.sin(math.tau * 3 * base_hz * t))
        pulse = 0.6 + 0.4 * math.sin(math.tau * firing_hz * t)
        v = tone * 0.5 * pulse + rumble[i] * noise * 6
        if clatter:
            phase = (t * clatter) % 1.0
            if phase < 0.08:
                v += raw[(i * 7) % n] * (1 - phase / 0.08) * 0.5
        out.append(v)
    fade = int(0.01 * RATE)                 # tiny crossfade at the seam
    for i in range(fade):
        f = i / fade
        out[i] = out[i] * f + out[n - fade + i] * (1 - f)
    return out


def _pow():
    rng = random.Random(2)
    n = int(RATE * 0.45)
    noise = _lowpass([rng.uniform(-1, 1) for _ in range(n)], 0.35)
    env = _env(n, 0.002, 4)
    out = []
    phase = 0.0
    for i in range(n):
        f = 120 * (1 - i / n) + 45          # pitch sweep down: the "thump"
        phase += math.tau * f / RATE
        out.append((noise[i] * 0.9 + math.sin(phase) * 0.8) * env[i])
    return out


def _boom():
    rng = random.Random(3)
    n = int(RATE * 1.8)
    raw = [rng.uniform(-1, 1) for _ in range(n)]
    low = _lowpass(_lowpass(raw, 0.03), 0.05)
    crack = _lowpass(raw, 0.5)
    out = []
    for i in range(n):
        t = i / n
        body = low[i] * 9 * (1 - t) ** 2
        hit = crack[i] * max(0.0, 1 - i / (RATE * 0.12)) ** 2
        rumble = math.sin(math.tau * 38 * i / RATE) * 0.5 * (1 - t) ** 3
        out.append(body + hit + rumble)
    return out


def _thud():
    rng = random.Random(4)
    n = int(RATE * 0.18)
    noise = _lowpass([rng.uniform(-1, 1) for _ in range(n)], 0.15)
    env = _env(n, 0.001, 3)
    return [(noise[i] + 0.5 * math.sin(math.tau * 90 * i / RATE)) * env[i] for i in range(n)]


def _crack():
    rng = random.Random(5)
    n = int(RATE * 0.14)
    env = _env(n, 0.0005, 5)
    return [rng.uniform(-1, 1) * env[i] + 0.4 * math.sin(math.tau * 1800 * i / RATE) * env[i]
            for i in range(n)]


def _clang():
    """Armor hit that doesn't destroy: a short noise hit plus inharmonic metal ringing."""
    rng = random.Random(6)
    n = int(RATE * 0.4)
    env = _env(n, 0.0005, 6)
    hit_n = int(RATE * 0.03)
    out = []
    for i in range(n):
        t = i / RATE
        ring = (math.sin(math.tau * 523 * t) + 0.7 * math.sin(math.tau * 1307 * t)
                + 0.45 * math.sin(math.tau * 2161 * t)) * 0.45
        hit = rng.uniform(-1, 1) * max(0.0, 1 - i / hit_n) if i < hit_n else 0.0
        out.append(ring * env[i] + hit)
    return out


def _tone(freqs, seconds, square=False, decay=1.0):
    n = int(RATE * seconds)
    env = _env(n, 0.005, decay)
    out = []
    for i in range(n):
        t = i / RATE
        v = 0.0
        for f in freqs:
            s = math.sin(math.tau * f * t)
            v += (1.0 if s >= 0 else -1.0) * 0.5 + s * 0.5 if square else s
        out.append(v * env[i])
    return out


class Sounds:
    ENGINE_CHANNELS = 8                 # 4 tanks x (idle, drive)

    def __init__(self, settings):
        self.settings = settings
        self.ok = False
        self.engines = {}               # tank id -> (idle channel, drive channel)
        self.free = []
        try:
            if not pygame.mixer.get_init():
                return
            pygame.mixer.set_num_channels(32)
            pygame.mixer.set_reserved(self.ENGINE_CHANNELS)
            self.free = [pygame.mixer.Channel(i) for i in range(self.ENGINE_CHANNELS)]
            self.idle = _to_sound(_engine(40, 12, 0.35, 0, seed=11), 0.55)
            self.drive = _to_sound(_engine(55, 18, 0.6, 14, seed=12), 0.8)
            self.fx = {
                "fire": _to_sound(_pow(), 0.9),
                "boom": _to_sound(_boom(), 1.0),
                "thud": _to_sound(_thud(), 0.6),
                "crack": _to_sound(_crack(), 0.6),
                "clang": _to_sound(_clang(), 0.7),
                "beep": _to_sound(_tone([660], 0.14), 0.45),
                "horn": _to_sound(_tone([440, 554], 0.55, square=True, decay=0.6), 0.5),
                "click": _to_sound(_tone([1200], 0.03), 0.25),
            }
            self.ok = True
        except (pygame.error, ValueError):
            self.ok = False

    # --- volumes ---------------------------------------------------------------------------
    def _fx_volume(self):
        s = self.settings
        return s.master_volume / 100 * s.sfx_volume / 100

    def _engine_volume(self):
        s = self.settings
        return s.master_volume / 100 * s.engine_volume / 100

    @staticmethod
    def _pan(world, x):
        p = max(0.0, min(1.0, x / world.size))
        return 1.0 - p * 0.8, 0.2 + p * 0.8        # never fully silent on one side

    # --- one-shots --------------------------------------------------------------------------
    def play(self, name, volume=1.0, pan=(1.0, 1.0)):
        if not self.ok:
            return
        ch = self.fx[name].play()
        if ch is not None:
            v = volume * self._fx_volume()
            ch.set_volume(v * pan[0], v * pan[1])

    def ui(self, name="click"):
        self.play(name, 0.8)

    def handle_events(self, world, events, own_id):
        if not self.ok or world is None:
            return
        for e in events:
            kind = e["type"]
            x = e.get("x", world.size / 2)
            pan = self._pan(world, x)
            if kind == "fire":
                self.play("fire", 1.0 if e.get("tank") == own_id else 0.6, pan)
            elif kind == "tank_destroyed":
                self.play("boom", 1.0, pan)
            elif kind in ("hit_wall", "hit_edge", "hit_wreck"):
                self.play("thud", 0.7, pan)
            elif kind == "shell_cancel":
                self.play("crack", 0.8, pan)
            elif kind == "hit_tank" and not e.get("kill", True):
                self.play("clang", 1.0 if own_id in (e.get("tank"), e.get("by")) else 0.7, pan)

    # --- engines ------------------------------------------------------------------------------
    def update_engines(self, world, own_id, active=True):
        """Call every frame with the drawn world."""
        if not self.ok:
            return
        seen = set()
        if world is not None and active:
            own = world.tanks.get(own_id)
            base = self._engine_volume()
            for t in world.tanks.values():
                if not t.alive or getattr(t, "ghost", False):
                    continue
                pair = self.engines.get(t.id)
                if pair is None:
                    if len(self.free) < 2:
                        continue
                    pair = (self.free.pop(), self.free.pop())
                    pair[0].play(self.idle, loops=-1)
                    pair[1].play(self.drive, loops=-1)
                    self.engines[t.id] = pair
                seen.add(t.id)
                top = t.vtype.speed * t.speed_mult or 1.0
                ratio = min(1.0, abs(t.speed) / top)
                drive = ratio if ratio > 0.05 else (0.5 if t.turning else 0.0)
                idle = 1.0 - min(1.0, drive * 1.5)
                if t.id == own_id:
                    v, pan = base, (1.0, 1.0)
                else:
                    d = math.hypot(t.x - own.x, t.y - own.y) if own is not None else 0.0
                    v = base * 0.45 * max(0.25, 1.0 - d / world.size)
                    pan = self._pan(world, t.x)
                pair[0].set_volume(v * idle * 0.6 * pan[0], v * idle * 0.6 * pan[1])
                pair[1].set_volume(v * drive * pan[0], v * drive * pan[1])
        for tid in [k for k in self.engines if k not in seen]:
            for ch in self.engines.pop(tid):
                ch.stop()
                self.free.append(ch)

    def stop_all(self):
        self.update_engines(None, None, active=False)
