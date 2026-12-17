"""Combat — run this file to play.

  python main.py                         main menu
  python main.py --quick                 straight into single player (last setup)
  python main.py --host                  host a LAN game (others join; Enter starts)
  python main.py --join                  search the LAN for games
  python main.py --join 192.168.1.20     join a host directly
  python main.py --join 127.0.0.1 --bot 3    a computer-driven player (testing with one person)
"""
import argparse
import os
import sys

from game import resources

if resources.frozen():
    # The exe has no console: give print() and tracebacks somewhere harmless to go (the log
    # file has everything). Don't chdir into the bundle, or Windows can't delete it at exit.
    for _name in ("stdout", "stderr"):
        if getattr(sys, _name) is None:
            setattr(sys, _name, open(os.devnull, "w"))
else:
    os.chdir(resources.PROJECT_DIR)

import pygame  # noqa: E402

import config  # noqa: E402
from game.client.app import App  # noqa: E402
from game.net.transport import NetSimConfig  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Combat")
    parser.add_argument("--windowed", action="store_true", help="start in a window")
    parser.add_argument("--seed", type=int, help="map seed (default: random)")
    parser.add_argument("--size", choices=config.MAP_SIZE_ORDER,
                        help="map size (default: from the last setup)")
    parser.add_argument("--netsim", help="fake network conditions, e.g. "
                        "latency=100,jitter=20,loss=5,dup=1,reorder=2 (ms one-way, percent)")
    parser.add_argument("--quick", action="store_true",
                        help="skip the menu: single player with the last setup")
    parser.add_argument("--remote-bots", action="store_true",
                        help="single player: targets join as virtual remote players")
    lan = parser.add_argument_group("LAN play")
    lan.add_argument("--host", action="store_true", help="host a LAN game")
    lan.add_argument("--join", nargs="?", const="", metavar="ADDRESS",
                     help="join a LAN game (no address: search the network)")
    lan.add_argument("--name", help="player name (default: your user name)")
    lan.add_argument("--bot", type=int, metavar="LEVEL",
                     help="let the AI drive this player (1-10)")
    lan.add_argument("--ai", type=int, help="AI tanks (single player: 1-3, host: 0-2)")
    lan.add_argument("--ai-level", type=int, help="AI level 1-10")
    lan.add_argument("--rounds", type=int, help="round wins needed to win a LAN match")
    lan.add_argument("--port", type=int, help="game port (default: from settings, 41971)")
    args = parser.parse_args()
    if args.host and args.join is not None:
        parser.error("use either --host or --join")
    mode = "host" if args.host else "join" if args.join is not None else \
        "single" if (args.quick or args.remote_bots) else "menu"

    if sys.platform == "win32":
        try:  # use the real monitor resolution, not a DPI-scaled one
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    pygame.mixer.pre_init(22050, -16, 2, 512)
    pygame.init()
    from game import diag
    from game.net.lan import default_name
    log_path = diag.setup(mode, args.name or default_name())
    print(f"Log: {log_path}")
    try:
        netsim = NetSimConfig.parse(args.netsim) if args.netsim else None
        App(fullscreen=False if args.windowed else None, seed=args.seed,
            map_size=args.size, netsim=netsim, remote_bots=args.remote_bots, mode=mode,
            join=args.join or None, name=args.name, bot_level=args.bot, ai_count=args.ai,
            ai_level=args.ai_level, rounds=args.rounds, port=args.port).run()
    finally:
        diag.shutdown()
        pygame.quit()


if __name__ == "__main__":
    main()
