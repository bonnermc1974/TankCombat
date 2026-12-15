"""Single-player rules, run by the host (design doc §5.6, §10).

- Rounds: when every AI tank is destroyed, the round is cleared and the next one starts on a new
  map (AI tanks don't respawn within a round).
- Score: the player's kills score the AI tank's kill value; AI-on-AI kills score nothing.
- Game over when the player's tank is destroyed.
"""
import random

import config
from game.sim import scoring
from game.sim.stats import BattleStats


class SinglePlayerRules:
    def __init__(self, player_peer_address, comms=False, seed=0):
        self.player_address = player_peer_address
        self.comms = comms
        self.rng = random.Random(seed)
        self.state = "waiting"          # waiting / playing / clear / over
        self.score = 0
        self.kills = 0
        self.rounds_cleared = 0
        self.clear_at = None
        self.stats = BattleStats()

    def _player_tank(self, host):
        p = host.peers.get(self.player_address)
        return host.world.tanks.get(p.tank_id) if p and p.joined else None

    def kill_values(self, host):
        ais = [t for t in host.world.tanks.values() if t.is_ai]
        out = {}
        for t in ais:
            level = host.roster.get(t.id, {}).get("level") or 1
            out[t.id] = scoring.kill_value(level, self.comms, host.world.settings.reload_s,
                                           len(ais), t.vtype.points_mult)
        return out

    def send_score(self, host):
        host.broadcast({"t": "score", "score": self.score, "kills": self.kills,
                        "round": self.rounds_cleared + 1,
                        "values": {str(k): v for k, v in self.kill_values(host).items()}})

    def on_events(self, host, events):
        if self.state != "playing":
            return
        player = self._player_tank(host)
        if player is not None:
            self.stats.track(player.id)
            self.stats.on_events(host.world, events)
        for e in events:
            if e["type"] != "tank_destroyed":
                continue
            victim = host.world.tanks.get(e["tank"])
            if victim is None:
                continue
            if victim.is_ai and player is not None and e["by"] == player.id:
                value = self.kill_values(host).get(victim.id, 0)
                self.score += value
                self.kills += 1
                host.broadcast({"t": "banner", "text": f"+{value}", "ticks": 60,
                                "x": victim.x, "y": victim.y})
                self.send_score(host)
            elif player is not None and victim.id == player.id:
                self.state = "over"
                names = {tid: r.get("name", "?") for tid, r in host.roster.items()}
                summary = self.stats.summary(player.id, names, config.TANK_LENGTH)
                levels = sorted((r.get("level") or 1) for r in host.roster.values()
                                if r["is_ai"])
                host.broadcast({"t": "game_over", "score": self.score, "kills": self.kills,
                                "rounds": self.rounds_cleared, "stats": summary,
                                "ai_levels": levels, "comms": self.comms,
                                "reload_s": host.world.settings.reload_s})

    def tick(self, host):
        w = host.world
        if self.state == "waiting":
            ais = [t for t in w.tanks.values() if t.is_ai]
            if self._player_tank(host) is not None and ais:
                self.state = "playing"
                host.start_round()          # same map: just the opening countdown
                self.send_score(host)
        elif self.state == "playing":
            if w.tick >= host.freeze_until:
                self.stats.tick(w)
            if not any(t.alive for t in w.tanks.values() if t.is_ai):
                self.state = "clear"
                self.rounds_cleared += 1
                self.clear_at = w.tick + round(config.ROUND_CLEAR_S * config.TICK_RATE)
                host.broadcast({"t": "banner", "text": f"ROUND {self.rounds_cleared} CLEAR",
                                "ticks": self.clear_at - w.tick})
        elif self.state == "clear" and w.tick >= self.clear_at:
            self.state = "playing"
            host.start_round(self.rng.randrange(1, 1_000_000))
            self.send_score(host)
