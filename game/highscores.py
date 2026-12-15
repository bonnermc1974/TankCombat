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


def summary_text(ai_levels, comms, reload_s, size, vehicle=None, ai_vehicles=None,
                 progressive=False):
    """e.g. "M vs 3 AI L1S/L3M/L5L comms 1.5s medium" (tank sizes as S/M/L). Progressive games
    show the levels reached and "prog"."""
    from game.content import vehicles
    ai_vehicles = list(ai_vehicles or [])
    short = [vehicles.get(ai_vehicles[i]).short if i < len(ai_vehicles) else ""
             for i in range(len(ai_levels))]
    levels = "/".join(f"L{v}{s}" for v, s in zip(ai_levels, short))
    me = f"{vehicles.get(vehicle).short} vs " if vehicle else ""
    return (f"{me}{len(ai_levels)} AI {levels}{' prog' if progressive else ''}"
            f"{' comms' if comms else ''} {reload_s:.1f}s "
            f"{size}")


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
