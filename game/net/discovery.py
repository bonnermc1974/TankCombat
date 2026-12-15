"""LAN game discovery (design doc §4.4).

- The host listens on the discovery port and answers requests directly, and also broadcasts a
  beacon about once a second.
- A searching client broadcasts a request about once a second (to every local subnet, the
  global broadcast address and localhost) and collects the answers.
Joining by IP doesn't need any of this.
"""
import json
import socket

import config

MAGIC_ASK = b"CMBT?"
MAGIC_BEACON = b"CMBT!"


def local_ipv4s():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:                                    # the address used for the default route
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))          # no packet is sent for UDP connect
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def broadcast_targets():
    """255.255.255.255 plus each local /24 broadcast (Windows sends the global broadcast out of
    one adapter only, which is often a virtual one)."""
    out = {"255.255.255.255", "127.0.0.1"}
    for ip in local_ipv4s():
        parts = ip.split(".")
        out.add(".".join(parts[:3] + ["255"]))
    return sorted(out)


def _socket(bind_port, broadcast=True):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if broadcast:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if hasattr(socket, "SIO_UDP_CONNRESET"):
        s.ioctl(socket.SIO_UDP_CONNRESET, False)
    s.bind(("0.0.0.0", bind_port))
    s.setblocking(False)
    return s


def _recv_all(sock):
    out = []
    while True:
        try:
            out.append(sock.recvfrom(4096))
        except BlockingIOError:
            return out
        except OSError:
            continue


class DiscoveryServer:
    """Runs on the host. info_fn() returns the beacon dict."""

    def __init__(self, info_fn, clock, port=config.DISCOVERY_PORT):
        self.info_fn = info_fn
        self.clock = clock
        self.port = port
        self.next_beacon = 0.0
        self.targets = broadcast_targets()
        try:
            self.sock = _socket(port)
        except OSError:
            self.sock = None                # port taken (another host on this PC): join by IP

    def _beacon(self):
        return MAGIC_BEACON + json.dumps(self.info_fn(), separators=(",", ":")).encode()

    def poll(self):
        if self.sock is None:
            return
        for data, addr in _recv_all(self.sock):
            if data.startswith(MAGIC_ASK):
                try:
                    self.sock.sendto(self._beacon(), addr)
                except OSError:
                    pass
        now = self.clock()
        if now >= self.next_beacon:
            self.next_beacon = now + 1.0
            pkt = self._beacon()
            for t in self.targets:
                try:
                    self.sock.sendto(pkt, (t, self.port))
                except OSError:
                    pass

    def close(self):
        if self.sock:
            self.sock.close()


class DiscoveryClient:
    """Runs on a searching client. games() returns what was heard in the last few seconds."""

    def __init__(self, clock, port=config.DISCOVERY_PORT):
        self.clock = clock
        self.port = port
        self.sock = _socket(0)
        self.found = {}                     # host id -> ((ip, game_port), info, last_seen)
        self.next_ask = 0.0
        self.targets = broadcast_targets()

    def poll(self):
        now = self.clock()
        if now >= self.next_ask:
            self.next_ask = now + 1.0
            for t in self.targets:
                try:
                    self.sock.sendto(MAGIC_ASK, (t, self.port))
                except OSError:
                    pass
        for data, addr in _recv_all(self.sock):
            if not data.startswith(MAGIC_BEACON):
                continue
            try:
                info = json.loads(data[len(MAGIC_BEACON):].decode())
            except ValueError:
                continue
            if info.get("game") != "Combat":
                continue
            key = info.get("id") or addr[0]
            old = self.found.get(key)
            # a host on this PC answers via localhost and its LAN address: keep the first
            ip = old[0][0] if old else addr[0]
            self.found[key] = ((ip, int(info.get("port", config.GAME_PORT))), info, now)

    def games(self, max_age=4.0):
        now = self.clock()
        out = [(addr, info) for addr, info, seen in self.found.values() if now - seen < max_age]
        out.sort(key=lambda g: (g[1].get("host_name", ""), g[0]))
        return out

    def close(self):
        self.sock.close()
