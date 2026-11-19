"""Socket backend adapted from QLTCPIP. See LICENSE and SOURCE_MANIFEST.json."""
# Copyright 2026 Steve Jennen; BSD-2-Clause.
import base64
import math
import select
import socket

MAX_PAYLOAD = 512
MAX_CHANNELS = 4

class Backend:
    def __init__(self):
        self.channels = {}
        self.next_channel = 1

    def close(self):
        for sock in self.channels.values():
            sock.close()
        self.channels.clear()

    def handle(self, request):
        op = request["op"]
        timeout = float(request.get("timeout", 0 if op == "read" else 10))
        if not math.isfinite(timeout) or not 0 <= timeout <= 60:
            raise ValueError("timeout must be between 0 and 60 seconds")
        if op == "open":
            if len(self.channels) >= MAX_CHANNELS:
                raise ValueError("channel limit reached")
            port = int(request["port"])
            if not 1 <= port <= 65535 or timeout == 0:
                raise ValueError("invalid port or connect timeout")
            # System DNS resolution may outlast the socket connect timeout.
            sock = socket.create_connection((request["host"], port), timeout)
            sock.setblocking(False)
            channel = self.next_channel
            self.next_channel += 1
            self.channels[channel] = sock
            return {"status": "ok", "channel": channel}
        sock = self.channels[request["channel"]]
        if op == "close":
            sock.close()
            del self.channels[request["channel"]]
            return {"status": "ok"}
        if op == "read":
            count = int(request.get("count", MAX_PAYLOAD))
            if not 1 <= count <= MAX_PAYLOAD:
                raise ValueError("invalid read count")
            if not select.select([sock], [], [], timeout)[0]:
                return {"status": "pending", "data": ""}
            try:
                data = sock.recv(count)
            except BlockingIOError:
                return {"status": "pending", "data": ""}
            return {"status": "ok" if data else "eof",
                    "data": base64.b64encode(data).decode("ascii")}
        if op == "write":
            data = base64.b64decode(request["data"], validate=True)
            if len(data) > MAX_PAYLOAD:
                raise ValueError("payload too large")
            if not data:
                return {"status": "ok", "count": 0}
            if not select.select([], [sock], [], timeout)[1]:
                return {"status": "pending", "count": 0}
            try:
                count = sock.send(data)
            except BlockingIOError:
                return {"status": "pending", "count": 0}
            return {"status": "ok", "count": count}
        raise ValueError("unknown operation")
