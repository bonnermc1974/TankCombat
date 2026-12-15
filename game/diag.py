"""Diagnostics: a log file per run, uncaught exceptions, hang detection and periodic stats.

Logs go to <data dir>/logs (Windows: %APPDATA%\\Combat\\logs, Linux: ~/.local/share/Combat/logs).
- Every uncaught exception is written with its traceback.
- Hang watchdog: if one frame takes longer than HANG_S, the stack of every thread is dumped
  into the log (faulthandler), so a freeze shows exactly where the program was stuck.
- Every STATS_S seconds a stats line: fps, slowest frame, ticks, network counters.
- Slow frames (> SLOW_FRAME_S) are logged with how long the game tick and drawing took.
"""
import faulthandler
import logging
import os
import platform
import sys
import threading
import time

import pygame

from game import storage
from game.version import BUILD_STEP, GAME_VERSION

HANG_S = 5.0
STATS_S = 10.0
SLOW_FRAME_S = 0.25
KEEP_LOGS = 20

log = logging.getLogger("combat")
_fault_file = None


def setup(mode, name):
    """Start logging for this run; returns the log file path."""
    global _fault_file
    folder = os.path.join(storage.data_dir(), "logs")
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(folder, f"combat-{stamp}-{mode}.log")
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(levelname)-7s "
                                           "%(name)s: %(message)s", "%H:%M:%S"))
    root = logging.getLogger("combat")
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    log.info("Combat %s (build step %d) mode=%s name=%s", GAME_VERSION, BUILD_STEP, mode, name)
    log.info("Python %s, pygame %s, SDL %s, %s", sys.version.split()[0], pygame.version.ver,
             ".".join(map(str, pygame.get_sdl_version())), platform.platform())
    log.info("argv: %s", " ".join(sys.argv[1:]))

    def excepthook(kind, value, tb):
        log.critical("Uncaught exception", exc_info=(kind, value, tb))
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = excepthook

    def thread_hook(args):
        log.critical("Uncaught exception in thread %s", args.thread,
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    threading.excepthook = thread_hook

    _fault_file = open(path, "a", encoding="utf-8")   # faulthandler writes here directly
    faulthandler.enable(_fault_file)
    _prune(folder)
    return path


def _prune(folder):
    try:
        files = sorted(f for f in os.listdir(folder) if f.endswith(".log"))
        for f in files[:-KEEP_LOGS]:
            os.remove(os.path.join(folder, f))
    except OSError:
        pass


def frame_started():
    """Re-arm the hang watchdog. Call once per frame."""
    if _fault_file is not None:
        faulthandler.dump_traceback_later(HANG_S, repeat=False, file=_fault_file)


def shutdown():
    if _fault_file is not None:
        faulthandler.cancel_dump_traceback_later()
    log.info("exit")
    logging.shutdown()


class FrameStats:
    """Collects per-frame timings and writes a stats line every STATS_S seconds."""

    def __init__(self):
        self.reset(time.perf_counter())

    def reset(self, now):
        self.since = now
        self.frames = 0
        self.ticks = 0
        self.worst = 0.0
        self.slow = 0

    def frame(self, now, frame_dt, ticks, tick_s, draw_s, extra_fn):
        self.frames += 1
        self.ticks += ticks
        self.worst = max(self.worst, frame_dt)
        if frame_dt > SLOW_FRAME_S:
            self.slow += 1
            log.warning("slow frame %.0f ms (game ticks %d took %.0f ms, draw %.0f ms)",
                        frame_dt * 1000, ticks, tick_s * 1000, draw_s * 1000)
        if now - self.since >= STATS_S:
            span = now - self.since
            log.info("stats: %.0f fps, %.1f ticks/s, worst frame %.0f ms, slow frames %d | %s",
                     self.frames / span, self.ticks / span, self.worst * 1000, self.slow,
                     extra_fn())
            self.reset(now)
