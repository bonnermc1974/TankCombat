"""UdpTransport: real UDP sockets (design doc §4.3). Peers are (ip, port) tuples."""
import errno
import socket

from game.net.transport import Transport

MAX_PACKET = 8192


class UdpTransport(Transport):
    def __init__(self, bind=("0.0.0.0", 0)):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if hasattr(socket, "SIO_UDP_CONNRESET"):
            # Windows: an ICMP "port unreachable" would otherwise make recvfrom raise and
            # kill the socket's reads; ignore it like every other platform does.
            self.sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        self.sock.bind(bind)
        self.sock.setblocking(False)
        self.address = self.sock.getsockname()
        self.sent = self.received = 0

    @property
    def port(self):
        return self.address[1]

    def send(self, peer, data):
        try:
            self.sock.sendto(data, peer)
            self.sent += 1
        except OSError:
            pass                        # unreachable / buffer full: same as a lost packet

    def poll(self):
        out = []
        while True:
            try:
                data, addr = self.sock.recvfrom(MAX_PACKET)
            except BlockingIOError:
                break
            except OSError as e:
                if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                    break
                continue                # e.g. a reset from an unreachable peer
            self.received += 1
            out.append((addr, data))
        return out

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def bind_game_port(first_port, tries=5):
    """Bind the host's game socket, trying the next ports if the first is taken."""
    last = None
    for p in range(first_port, first_port + tries):
        try:
            return UdpTransport(("0.0.0.0", p))
        except OSError as e:
            last = e
    raise last
