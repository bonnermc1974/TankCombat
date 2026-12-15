"""Reliable, ordered messages over an unreliable transport (design doc §4.2).

Each message gets a sequence number and is resent until the other side acknowledges it. The
receiver delivers messages in order exactly once, and acknowledges cumulatively ("I have
everything up to N").
"""
from game.net import protocol


class ReliableChannel:
    RESEND_S = 0.15
    MAX_RESENDS_PER_UPDATE = 16     # a backlog can't flood the network or stall the frame

    def __init__(self, transport, peer, clock):
        self.transport = transport
        self.peer = peer
        self.clock = clock
        self.next_seq = 1
        self.unacked = {}           # seq -> [packet bytes, last send time]
        self.expected = 1           # next seq to deliver
        self.pending = {}           # out-of-order seq -> message
        self.resends = 0

    def send(self, message: dict):
        seq = self.next_seq
        self.next_seq += 1
        pkt = protocol.pack_reliable(seq, message)
        self.unacked[seq] = [pkt, self.clock()]
        self.transport.send(self.peer, pkt)

    def on_packet(self, data):
        """Feed a RELIABLE or ACK packet. Returns messages now deliverable, in order."""
        kind = data[0]
        if kind == protocol.ACK:
            upto = protocol.unpack_ack(data)
            for seq in [s for s in self.unacked if s <= upto]:
                del self.unacked[seq]
            return []
        seq, msg = protocol.unpack_reliable(data)
        out = []
        if seq >= self.expected and seq not in self.pending:
            self.pending[seq] = msg
            while self.expected in self.pending:
                out.append(self.pending.pop(self.expected))
                self.expected += 1
        self.transport.send(self.peer, protocol.pack_ack(self.expected - 1))
        return out

    def update(self):
        """Resend anything not acknowledged in time. Call every tick."""
        now = self.clock()
        budget = self.MAX_RESENDS_PER_UPDATE
        for seq in sorted(self.unacked):
            entry = self.unacked[seq]
            if now - entry[1] >= self.RESEND_S:
                entry[1] = now
                self.resends += 1
                self.transport.send(self.peer, entry[0])
                budget -= 1
                if budget <= 0:
                    break
