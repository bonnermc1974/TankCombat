"""Single-player top-10 high scores (design doc §10.2), in <data dir>/highscores.json."""
import datetime
import json
import os

from game import storage

KEEP = 10


def _path():
    return os.path.join(storage.data_dir(), "highscores.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return [e for e in data if isinstance(e, dict) and "score" in e][:KEEP]
    except (OSError, ValueError):
        return []


def summary_text(ai_levels, comms, reload_s, size):
    levels = "/".join(f"L{v}" for v in ai_levels)
    return (f"{len(ai_levels)} AI {levels}{' comms' if comms else ''} {reload_s:.1f}s {size}")


def add(name, score, kills, rounds, settings_text):
    """Insert a result; returns its rank (1-based) if it made the table, else None."""
    entries = load()
    entry = {"name": name[:16], "score": int(score), "kills": kills, "rounds": rounds,
             "date": datetime.date.today().isoformat(), "settings": settings_text}
    entries.append(entry)
    entries.sort(key=lambda e: -e["score"])
    rank = entries.index(entry) + 1
    entries = entries[:KEEP]
    if rank > KEEP:
        return None
    try:
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=1)
    except OSError:
        return None
    return rank
