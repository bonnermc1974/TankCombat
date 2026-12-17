"""Build the stand-alone game with PyInstaller (build step 7, design doc §14).

    python build.py            dist/Combat.exe (Windows) or dist/Combat (Linux), one file
    python build.py --onedir   dist/Combat/ folder instead (starts faster, more files)

Needs the packages in requirements-dev.txt. The icon (drawn from the game's own tank art) and
the Windows version info are generated into build/ each time, so there are no files to keep
in step by hand. Settings, high scores and logs are not in the exe: they stay in the player's
data folder (%APPDATA%\\Combat), so a new exe keeps them.
"""
import argparse
import os
import struct
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build")
DIST = os.path.join(ROOT, "dist")
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def make_icon(path):
    """Write a .ico with PNG images of the tank in several sizes (no Pillow needed)."""
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import io

    import pygame
    from game.client.tankart import tank_icon
    pygame.init()
    images = []
    for size in ICON_SIZES:
        buf = io.BytesIO()
        pygame.image.save(tank_icon(size), buf, "icon.png")
        images.append((size, buf.getvalue()))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, blobs = b"", b""
    for size, png in images:
        dim = 0 if size >= 256 else size            # 0 means 256 in an icon directory
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset)
        blobs += png
        offset += len(png)
    with open(path, "wb") as f:
        f.write(header + entries + blobs)


def make_version_file(path):
    """Windows file properties: product name and version shown in Explorer."""
    from game.version import GAME_VERSION
    nums = tuple(int(n) for n in GAME_VERSION.split(".")) + (0,)
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'Combat - top-down tank game'),
      StringStruct('ProductName', 'Combat'),
      StringStruct('FileVersion', '{GAME_VERSION}'),
      StringStruct('ProductVersion', '{GAME_VERSION}'),
      StringStruct('OriginalFilename', 'Combat.exe'),
      StringStruct('InternalName', 'Combat')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def main():
    parser = argparse.ArgumentParser(description="Build Combat with PyInstaller")
    parser.add_argument("--onedir", action="store_true", help="a folder instead of one file")
    args = parser.parse_args()

    os.chdir(ROOT)
    sys.path.insert(0, ROOT)
    try:
        import PyInstaller.__main__
    except ImportError:
        sys.exit("PyInstaller is missing: pip install -r requirements-dev.txt")
    import pygame
    if not getattr(pygame, "IS_CE", False):
        print("warning: this is classic pygame, not pygame-ce (see README)")

    os.makedirs(BUILD, exist_ok=True)
    icon = os.path.join(BUILD, "combat.ico")
    make_icon(icon)
    splash = [n for n in ("CombatTank.png", "CombatTank.jpeg", "CombatTank.jpg")
              if os.path.exists(os.path.join(ROOT, n))]

    opts = ["main.py", "--name", "Combat", "--noconfirm", "--clean", "--windowed",
            "--onedir" if args.onedir else "--onefile",
            "--distpath", DIST, "--workpath", os.path.join(BUILD, "pyinstaller"),
            "--specpath", BUILD, "--icon", icon, "--exclude-module", "tkinter"]
    for name in splash:
        opts += ["--add-data", f"{os.path.join(ROOT, name)}{os.pathsep}."]
    if sys.platform == "win32":
        version = os.path.join(BUILD, "version_info.txt")
        make_version_file(version)
        opts += ["--version-file", version]
    PyInstaller.__main__.run(opts)

    exe = os.path.join(DIST, "Combat", "Combat") if args.onedir else os.path.join(DIST, "Combat")
    if sys.platform == "win32":
        exe += ".exe"
    print(f"\nBuilt {exe} ({os.path.getsize(exe) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
