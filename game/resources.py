"""Where the game's own files (the splash picture) are: the project folder when run from
source, the unpacked bundle (sys._MEIPASS) when run as a PyInstaller exe (design doc §14)."""
import os
import sys

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def frozen():
    """True when running as a packaged exe."""
    return getattr(sys, "frozen", False)


def base_dir():
    return getattr(sys, "_MEIPASS", PROJECT_DIR)


def path(name):
    return os.path.join(base_dir(), name)
