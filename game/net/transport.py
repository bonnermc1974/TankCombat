"""Transports (design doc §4.3) and the network simulator (§4.6).

A transport sends and receives whole datagrams (bytes) to and from peer addresses. Delivery is
unreliable, like UDP: anything above this layer must cope with loss, duplicates and reordering.
"""
from dataclasses import dataclass
import heapq
import itertools
import random


class Transport:
    address = None

    def send(self, peer, data: bytes):
        raise NotImplementedError

    def poll(self):
        """Returns a list of (peer, bytes) received since the last poll."""
        raise NotImplementedError

    def close(self):
        pass


# --- in-process ------------------------------------------------------------------------

class LocalHub:
    """A fake network inside one process: a mailbox per address."""

    def __init__(self):
        self.boxes = {}

    def register(self, address):
        self.boxes.setdefault(address, [])

    def deliver(self, src, dst, data):
        box = self.boxes.get(dst)
        if box is not None:
            box.append((src, data))


class LocalTransport(Transport):
    """In-memory transport: perfect, instant delivery. Used by single player and tests."""

    def __init__(self, hub: LocalHub, address):
        self.hub = hub
        self.address = address
        hub.register(address)

    def send(self, peer, data):
        self.hub.deliver(self.address, peer, bytes(data))

    def poll(self):
        box = self.hub.boxes.get(self.address, [])
        out = list(box)
        box.clear()
        return out

    def close(self):
        self.hub.boxes.pop(self.address, None)


# --- network simulator -------------------------------------------------------------------

@dataclass
class NetSimConfig:
    """Fake network conditions, applied to every packet a SimulatedTransport sends.
    latency_ms is one-way, so the round trip is twice this."""
    latency_ms: float = 0.0
    jitter_ms: float = 0.0
    loss: float = 0.0           # 0..1
    duplicate: float = 0.0      # 0..1
    reorder: float = 0.0        # 0..1: extra delay for some packets so they arrive out of order
    name: str = "off"

    @property
    def active(self):
        return any((self.latency_ms, self.jitter_ms, self.loss, self.duplicate, self.reorder))

    def label(self):
        if not self.active:
            return "NETSIM off"
        return (f"NETSIM {self.name}: {self.latency_ms:.0f}ms ±{self.jitter_ms:.0f} each way, "
                f"{self.loss * 100:.0f}% loss")

    def copy_from(self, other):
        for f in ("latency_ms", "jitter_ms", "loss", "duplicate", "reorder", "name"):
            setattr(self, f, getattr(other, f))

    @classmethod
    def parse(cls, text):
        """'latency=100,jitter=20,loss=5,dup=1,reorder=2' (percentages for the last three)."""
        cfg = cls(name="custom")
        for part in filter(None, (p.strip() for p in text.split(","))):
            key, _, val = part.partition("=")
            v = float(val)
            if key in ("latency", "lat"):
                cfg.latency_ms = v
            elif key == "jitter":
                cfg.jitter_ms = v
            elif key == "loss":
                cfg.loss = v / 100
            elif key in ("dup", "duplicate"):
                cfg.duplicate = v / 100
            elif key == "reorder":
                cfg.reorder = v / 100
            else:
                raise ValueError(f"unknown netsim setting: {key}")
        return cfg


PRESETS = [
    NetSimConfig(name="off"),
    NetSimConfig(2, 1, 0.0, name="LAN"),
    NetSimConfig(50, 10, 0.01, name="good internet"),
    NetSimConfig(100, 20, 0.05, 0.01, 0.02, name="internet"),
    NetSimConfig(200, 60, 0.15, 0.03, 0.05, name="bad"),
]


class SimulatedTransport(Transport):
    """Wraps any transport and delays, drops, duplicates and reorders outgoing packets.
    The config object is shared, so changing it takes effect immediately everywhere."""

    def __init__(self, inner: Transport, config: NetSimConfig, clock, seed=None):
        self.inner = inner
        self.address = inner.address
        self.config = config
        self.clock = clock
        self.rng = random.Random(seed)
        self.queue = []                    # (due_time, order, peer, data)
        self.counter = itertools.count()
        self.sent = self.dropped = 0
        self.bytes_out = self.bytes_in = self.packets_in = 0

    def send(self, peer, data):
        cfg = self.config
        self.sent += 1
        self.bytes_out += len(data)
        if not cfg.active:
            self.inner.send(peer, data)
            return
        copies = 2 if self.rng.random() < cfg.duplicate else 1
        for _ in range(copies):
            if self.rng.random() < cfg.loss:
                self.dropped += 1
                continue
            delay = cfg.latency_ms + self.rng.uniform(-cfg.jitter_ms, cfg.jitter_ms)
            if self.rng.random() < cfg.reorder:
                delay += self.rng.uniform(20, 80)
            due = self.clock() + max(0.0, delay) / 1000
            heapq.heappush(self.queue, (due, next(self.counter), peer, bytes(data)))

    def flush(self):
        now = self.clock()
        while self.queue and self.queue[0][0] <= now:
            _, _, peer, data = heapq.heappop(self.queue)
            self.inner.send(peer, data)

    def poll(self):
        self.flush()
        got = self.inner.poll()
        self.packets_in += len(got)
        self.bytes_in += sum(len(d) for _, d in got)
        return got

    def close(self):
        self.inner.close()
