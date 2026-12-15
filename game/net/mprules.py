"""Multiplayer rules, run by the host (design doc §5.7, §10.3).

- The host starts the match from the lobby. Each round is on a new map.
- A round ends when one human is left (they win it), or none (a draw). Ghosts don't count.
- AI tanks hunt humans only, and respawn 5-20 s after being destroyed at a spawn no human can see.
- The first human to reach the rounds-to-win setting wins the match. Results per battle (with
  accuracy, longest hit, distance driven, streaks, nemesis...) are shown to everyone and saved
  by the host; there is no multiplayer high-score table.
"""
import datetime
import logging
import math
import random

import config
from game.sim.stats import BattleStats

log = logging.getLogger("combat.rules")


class MultiplayerRules:
    needs_lobby = True

    def __init__(self, rounds_to_win=config.DEFAULT_ROUNDS_TO_WIN, seed=0, save_fn=None):
        self.rounds_to_win = rounds_to_win
        self.rng = random.Random(seed)
        self.save_fn = save_fn
        self.state = "lobby"            # lobby / playing / round_over / over
        self.next_at = None
        self.respawn_at = {}            # AI tank id -> host tick
        self.stats = BattleStats()      # human tanks only
        self.seeds = []
        self.results = None
        self.match_humans = 0
        self.rounds_played = 0

    # --- helpers -----------------------------------------------------------------------------
    def _humans(self, host):
        return [t for t in host.world.tanks.values() if not t.is_ai and not t.retired]

    def _names(self, host):
        return {tid: r.get("name", "?") for tid, r in host.roster.items()}

    def scoreboard(self, host):
        names = self._names(host)
        rows = []
        for tid in self.stats.tanks:
            t = host.world.tanks.get(tid)
            if t is None:
                continue
            row = {"tank": tid, "name": names.get(tid, "?"), "color": t.color,
                   "left": t.retired}
            row.update(self.stats.summary(tid, names, config.TANK_LENGTH))
            rows.append(row)
        rows.sort(key=lambda r: (-r["wins"], -(r["kills_human"] + r["kills_ai"]), r["deaths"]))
        return rows

    def _send_scores(self, host):
        host.broadcast({"t": "mp_score", "rounds_to_win": self.rounds_to_win,
                        "rows": self.scoreboard(host)})

    def welcome(self, host, peer):
        peer.channel.send({"t": "mp_score", "rounds_to_win": self.rounds_to_win,
                           "rows": self.scoreboard(host)})
        if self.state == "over" and self.results:
            peer.channel.send({"t": "match_over", **self.results})

    # --- flow -----------------------------------------------------------------------------------
    def can_start(self, host):
        return self.state == "lobby" and host.state == "lobby" and len(self._humans(host)) >= 2

    def start_match(self, host):
        if not self.can_start(host):
            return False
        self.stats = BattleStats()
        self.respawn_at = {}
        self.results = None
        self.rounds_played = 0
        self.seeds = [host.mapdata.seed]
        humans = self._humans(host)
        self.match_humans = len(humans)
        for t in humans:
            self.stats.track(t.id)
        self.state = "playing"
        host.start_round()
        self._send_scores(host)
        log.info("match started: %d players, first to %d", self.match_humans,
                 self.rounds_to_win)
        return True

    def on_events(self, host, events):
        if self.state not in ("playing", "round_over"):
            return
        w = host.world
        self.stats.on_events(w, events)
        for e in events:
            if e["type"] != "tank_destroyed":
                continue
            victim = w.tanks.get(e["tank"])
            if victim is not None and victim.is_ai and self.state == "playing":
                delay = self.rng.uniform(*config.AI_RESPAWN_S)
                self.respawn_at[victim.id] = w.tick + round(delay * config.TICK_RATE)
            self._send_scores(host)

    def tick(self, host):
        w = host.world
        if self.state == "playing":
            if w.tick >= host.freeze_until:
                self.stats.tick(w)
            for tid, at in list(self.respawn_at.items()):
                if w.tick >= at:
                    spawn = self.safe_spawn(host, w.tanks[tid])
                    if spawn is not None:
                        w.respawn(w.tanks[tid], spawn)
                        del self.respawn_at[tid]
                    else:
                        self.respawn_at[tid] = w.tick + config.TICK_RATE // 2
            humans = self._humans(host)
            if len(humans) <= 1 and self.match_humans >= 2:     # everyone else left
                self._match_over(host, humans[0].id if humans else None)
                return
            # ghosts (disconnected players) don't keep a round going and can't win it
            alive = [t for t in humans if t.alive and not t.ghost]
            if len(alive) <= 1 and w.tick >= host.freeze_until:
                winner = alive[0] if alive else None
                if winner is not None:
                    self.stats.stat(winner.id)["wins"] += 1
                    name = host.roster.get(winner.id, {}).get("name", "?")
                    text = f"{name.upper()} WINS THE ROUND"
                else:
                    text = "DRAW"
                self.rounds_played += 1
                self.state = "round_over"
                self.next_at = w.tick + round(config.ROUND_CLEAR_S * config.TICK_RATE)
                host.broadcast({"t": "banner", "text": text, "ticks": self.next_at - w.tick})
                self._send_scores(host)
        elif self.state == "round_over" and w.tick >= self.next_at:
            wins = {tid: s["wins"] for tid, s in self.stats.tanks.items()}
            if wins and max(wins.values()) >= self.rounds_to_win:
                self._match_over(host, max(wins, key=wins.get))
                return
            self.state = "playing"
            self.respawn_at = {}
            self.stats.new_round()
            seed = self.rng.randrange(1, 1_000_000)
            self.seeds.append(seed)
            host.start_round(seed)

    def _match_over(self, host, winner_id):
        self.state = "over"
        rows = self.scoreboard(host)
        winner = host.roster.get(winner_id, {}).get("name") if winner_id is not None else None
        self.results = {"winner": winner, "rows": rows, "rounds_to_win": self.rounds_to_win,
                        "rounds": self.rounds_played, "map_size": host.mapdata.size_name}
        host.broadcast({"t": "match_over", **self.results})
        log.info("match over, winner %s", winner)
        if self.save_fn is not None:
            self.save_fn({"date": datetime.datetime.now().isoformat(timespec="seconds"),
                          "seeds": self.seeds, "reload_s": host.world.settings.reload_s,
                          **self.results})

    def back_to_lobby(self, host):
        self.state = "lobby"
        self.respawn_at = {}
        host.to_lobby()

    # --- AI respawn -----------------------------------------------------------------------------
    def safe_spawn(self, host, tank):
        """A spawn no human can see and nothing blocks; the tank's own spawn first, then the
        one farthest from the humans (design doc §5.7)."""
        w = host.world
        humans = [t for t in w.tanks.values() if not t.is_ai and t.alive]
        options = []
        for i, sp in enumerate(w.spawns):
            x, y, a = sp
            ox, oy, oa = tank.x, tank.y, tank.angle
            tank.x, tank.y, tank.angle = x, y, a
            blocked = w._tank_blocked(tank, x, y, a)
            tank.x, tank.y, tank.angle = ox, oy, oa
            if blocked:
                continue
            if any(w.line_clear(h.x, h.y, x, y) for h in humans):
                continue
            far = min((math.hypot(h.x - x, h.y - y) for h in humans), default=0.0)
            options.append((i != tank.spawn_index, -far, sp))
        if not options:
            return None
        return min(options)[2]
