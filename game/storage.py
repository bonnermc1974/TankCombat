"""Where local player data lives: %APPDATA%\\Combat on Windows, ~/.local/share/Combat elsewhere."""
import json
import os


def data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    path = os.path.join(base, "Combat")
    os.makedirs(path, exist_ok=True)
    return path


def append_json_list(filename, item, keep=200):
    path = os.path.join(data_dir(), filename)
    try:
        with open(path, encoding="utf-8") as f:
            items = json.load(f)
    except (OSError, ValueError):
        items = []
    items.append(item)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items[-keep:], f, indent=1)
    return path
