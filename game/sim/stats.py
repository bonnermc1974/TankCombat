"""Battle statistics for the results screens (design doc §10.3): accuracy, longest hit,
distance driven, kill streaks, nemesis... Fed with world events and called once per tick."""
import math


def _blank():
    return {"shots": 0, "hits": 0, "kills_human": 0, "kills_ai": 0, "deaths": 0,
            "wins": 0, "longest_hit": 0.0, "distance": 0.0, "best_streak": 0,
            "streak": 0, "alive_ticks": 0, "killed_by": {}, "victims": {}}


class BattleStats:
    def __init__(self):
        self.tanks = {}

    def stat(self, tid):
        return self.tanks.setdefault(tid, _blank())

    def track(self, tid):
        self.stat(tid)

    def tick(self, world):
        for tid, s in self.tanks.items():
            t = world.tanks.get(tid)
            if t is None or not t.alive or t.ghost:
                continue
            s["alive_ticks"] += 1
            s["distance"] += math.hypot(t.x - t.prev_x, t.y - t.prev_y)

    def new_round(self):
        for s in self.tanks.values():
            s["streak"] = 0

    def on_events(self, world, events):
        for e in events:
            kind = e["type"]
            if kind == "fire" and e["tank"] in self.tanks:
                self.tanks[e["tank"]]["shots"] += 1
            elif kind == "hit_tank" and e.get("by") in self.tanks:
                s = self.tanks[e["by"]]
                s["hits"] += 1
                s["longest_hit"] = max(s["longest_hit"], e.get("dist", 0.0))
            elif kind == "tank_destroyed":
                victim = world.tanks.get(e["tank"])
                by = e.get("by")
                if victim is None:
                    continue
                if victim.id in self.tanks:
                    v = self.tanks[victim.id]
                    v["deaths"] += 1
                    v["streak"] = 0
                    if by is not None and by != victim.id:
                        v["killed_by"][str(by)] = v["killed_by"].get(str(by), 0) + 1
                if by in self.tanks and by != victim.id:
                    k = self.tanks[by]
                    k["kills_ai" if victim.is_ai else "kills_human"] += 1
                    k["streak"] += 1
                    k["best_streak"] = max(k["best_streak"], k["streak"])
                    k["victims"][str(victim.id)] = k["victims"].get(str(victim.id), 0) + 1

    def summary(self, tid, names, tank_len):
        """Plain, JSON-friendly numbers for one tank."""
        s = self.stat(tid)

        def top(d):
            if not d:
                return None
            key = max(d, key=d.get)
            return f"{names.get(int(key), '?')} x{d[key]}"
        return {
            "shots": s["shots"], "hits": s["hits"],
            "accuracy": round(100 * s["hits"] / s["shots"]) if s["shots"] else 0,
            "kills_human": s["kills_human"], "kills_ai": s["kills_ai"],
            "deaths": s["deaths"], "wins": s["wins"],
            "longest_hit": round(s["longest_hit"] / tank_len, 1),    # in tank lengths
            "distance": round(s["distance"] / tank_len),             # in tank lengths
            "best_streak": s["best_streak"],
            "time_alive": round(s["alive_ticks"] / 60),
            "nemesis": top(s["killed_by"]), "favorite_victim": top(s["victims"]),
        }
