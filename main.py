"""Combat — run this file to play:  python main.py  [--windowed] [--seed N] [--size medium]"""
import argparse
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))

import pygame  # noqa: E402

import config  # noqa: E402
from game.client.app import App  # noqa: E402
from game.net.transport import NetSimConfig  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Combat")
    parser.add_argument("--windowed", action="store_true", help="start in a window")
    parser.add_argument("--seed", type=int, help="map seed (default: random)")
    parser.add_argument("--size", choices=config.MAP_SIZE_ORDER, default=config.DEFAULT_MAP_SIZE,
                        help="map size")
    parser.add_argument("--netsim", help="fake network conditions, e.g. "
                        "latency=100,jitter=20,loss=5,dup=1,reorder=2 (ms one-way, percent)")
    parser.add_argument("--remote-bots", action="store_true",
                        help="target tanks join as virtual remote players over the network")
    args = parser.parse_args()

    if sys.platform == "win32":
        try:  # use the real monitor resolution, not a DPI-scaled one
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    pygame.mixer.pre_init(22050, -16, 1, 512)
    pygame.init()
    try:
        netsim = NetSimConfig.parse(args.netsim) if args.netsim else None
        App(fullscreen=config.FULLSCREEN and not args.windowed, seed=args.seed,
            map_size=args.size, netsim=netsim, remote_bots=args.remote_bots).run()
    finally:
        pygame.quit()


if __name__ == "__main__":
    main()
