"""ScoreBridge Cloud source: read a ScoreBridge's raw console bytes from the cloud relay, over the internet.

    wss://relay.cloud.scorereaders.com/?bridge=sb-a8032a123456     Authorization: Bearer sbc_...

The bytes are exactly what the bridge would send over TCP or USB, so they go into the same decoders. Dependency-
free (socket + ssl + a small WebSocket client). The server certificate is always verified, the token only goes in
a header (never in the URL, so it isn't logged), and plain ws:// is refused except to localhost (tests).
See docs/CLOUD.md.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import time
import urllib.parse

DEFAULT_URL = "wss://relay.cloud.scorereaders.com"
_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC11B65"
PING_EVERY_S = 240  # the relay drops connections idle for 10 minutes
MAX_MESSAGE = 1 << 20


class CloudError(Exception):
    pass


def valid_bridge(b: str) -> bool:
    return (isinstance(b, str) and b.startswith("sb-") and len(b) == 15
            and all(c in "0123456789abcdef" for c in b[3:]))


def clean_bridge(b: str) -> str:
    """'SB-A8032A123456', 'a8:03:2a:12:34:56' or 'sb-a8032a123456' -> 'sb-a8032a123456' ('' if it isn't one)."""
    s = str(b or "").strip().lower()
    if s.startswith("sb-"):
        s = s[3:]
    s = "".join(c for c in s if c in "0123456789abcdef")
    return "sb-" + s if len(s) == 12 else ""


class SeqFilter:
    """Drops relay batches that arrive late (the cloud can reorder them); a new boot id starts over."""

    def __init__(self):
        self.boot = None
        self.seq = 0
        self.dropped = 0

    def accept(self, boot, seq) -> bool:
        if boot != self.boot:
            self.boot, self.seq = boot, seq
            return True
        if seq <= self.seq:
            self.dropped += 1
            return False
        self.seq = seq
        return True


class WebSocket:
    """Just enough RFC 6455 for a client: text/binary messages, ping/pong, close. Not thread-safe."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""
        self.kind, self.parts = None, []  # a message split over frames

    @classmethod
    def connect(cls, url: str, headers: dict, timeout: float = 10.0, ssl_context=None) -> "WebSocket":
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("wss", "ws"):
            raise CloudError(f"not a WebSocket address: {url}")
        host = u.hostname or ""
        if u.scheme == "ws" and host not in ("127.0.0.1", "localhost", "::1"):
            raise CloudError("the cloud relay must use wss:// (TLS)")
        port = u.port or (443 if u.scheme == "wss" else 80)
        raw = socket.create_connection((host, port), timeout=timeout)
        try:
            if u.scheme == "wss":
                ctx = ssl_context or ssl.create_default_context()
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                raw = ctx.wrap_socket(raw, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode()
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            lines = [f"GET {path} HTTP/1.1", f"Host: {u.netloc}", "Upgrade: websocket", "Connection: Upgrade",
                     f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
            lines += [f"{k}: {v}" for k, v in headers.items()]
            raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = raw.recv(4096)
                if not chunk:
                    raise CloudError("the relay closed the connection")
                head += chunk
                if len(head) > 16384:
                    raise CloudError("bad answer from the relay")
            head, rest = head.split(b"\r\n\r\n", 1)
            status = head.split(b"\r\n", 1)[0].decode("latin-1")
            if " 101 " not in status + " ":
                code = status.split(" ")[1] if " " in status else "?"
                raise CloudError({"401": "the relay refused the token (sign in again / new token)",
                                  "403": "not allowed: check the token and that this bridge is paired to your "
                                         "account",
                                  "429": "too many connections to this bridge"}.get(code, f"relay said {status}"))
            want = base64.b64encode(hashlib.sha1(key.encode() + _GUID).digest()).decode()
            got = ""
            for line in head.split(b"\r\n")[1:]:
                k, _, v = line.decode("latin-1").partition(":")
                if k.strip().lower() == "sec-websocket-accept":
                    got = v.strip()
            if got != want:
                raise CloudError("bad WebSocket handshake from the relay")
        except BaseException:
            raw.close()
            raise
        ws = cls(raw)
        ws.buf = rest
        return ws

    def _frame(self):
        """(fin, opcode, payload) from the buffer, or None until a whole frame is there. Nothing is consumed
        before that, so a read timeout in the middle of a frame loses nothing."""
        buf = self.buf
        if len(buf) < 2:
            return None
        b0, b1 = buf[0], buf[1]
        n, i = b1 & 0x7F, 2
        if n == 126:
            if len(buf) < 4:
                return None
            n, i = struct.unpack(">H", buf[2:4])[0], 4
        elif n == 127:
            if len(buf) < 10:
                return None
            n, i = struct.unpack(">Q", buf[2:10])[0], 10
        if n > MAX_MESSAGE:
            raise ConnectionError("message too large")
        mask = None
        if b1 & 0x80:
            if len(buf) < i + 4:
                return None
            mask, i = buf[i:i + 4], i + 4
        if len(buf) < i + n:
            return None
        data, self.buf = buf[i:i + n], buf[i + n:]
        if mask:
            data = bytes(b ^ mask[j & 3] for j, b in enumerate(data))
        return b0 & 0x80, b0 & 0x0F, data

    def _next_frame(self):
        while True:
            f = self._frame()
            if f is not None:
                return f
            chunk = self.sock.recv(65536)  # socket.timeout passes through; the buffer is kept
            if not chunk:
                raise ConnectionError("relay connection closed")
            self.buf += chunk

    def _send(self, opcode: int, payload: bytes):
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytes([0x80 | opcode])
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(hdr + mask + masked)

    def send_text(self, text: str):
        self._send(0x1, text.encode())

    def recv(self):
        """Next text/binary message (str or bytes). Answers pings. Raises ConnectionError on close.
        socket.timeout passes through (nothing arrived)."""
        while True:
            fin, op, data = self._next_frame()
            if op == 0x8:
                raise ConnectionError("relay closed the connection")
            if op == 0x9:
                self._send(0xA, data)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2):
                self.kind, self.parts = op, [data]
            elif op == 0x0 and self.kind:
                self.parts.append(data)
            else:
                continue
            if fin:
                msg, kind = b"".join(self.parts), self.kind
                self.kind, self.parts = None, []
                return msg.decode("utf-8", "replace") if kind == 0x1 else msg

    def close(self):
        try:
            self._send(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class CloudSource:
    """Used by Reader.run_cloud(): connect, then call poll() for console bytes until it raises."""

    def __init__(self, url: str, bridge: str, token: str, user_agent: str = "ScoreReader"):
        self.url = (url or DEFAULT_URL).rstrip("/")
        self.bridge = clean_bridge(bridge)
        self.token = (token or "").strip()
        self.user_agent = user_agent
        self.ws: WebSocket | None = None
        self.filter = SeqFilter()
        self.bridge_online: bool | None = None
        self.last_sent = 0.0

    def check(self):
        if not self.bridge:
            raise CloudError("set cloud.bridge to the bridge's id (sb- and 12 letters/digits, on its label)")
        if not self.token.startswith("sbc_"):
            raise CloudError("set cloud.token to a ScoreReader token from your ScoreBridge Cloud account")

    def connect(self, timeout: float = 10.0, ssl_context=None):
        self.check()
        base = self.url if urllib.parse.urlsplit(self.url).path else self.url + "/"
        full = base + ("&" if "?" in base else "?") + "bridge=" + self.bridge
        self.ws = WebSocket.connect(full, {"Authorization": f"Bearer {self.token}", "User-Agent": self.user_agent},
                                    timeout=timeout, ssl_context=ssl_context)
        self.ws.sock.settimeout(1.0)
        self.send({"t": "hello"})

    def send(self, msg: dict):
        self.ws.send_text(json.dumps(msg))
        self.last_sent = time.time()

    def poll(self) -> bytes:
        """Console bytes that arrived (b"" when none in the last second). Keeps the connection alive."""
        if time.time() - self.last_sent > PING_EVERY_S:
            self.send({"t": "ping"})
        try:
            msg = self.ws.recv()
        except (socket.timeout, TimeoutError):
            return b""
        if isinstance(msg, bytes):
            return b""
        try:
            m = json.loads(msg)
        except ValueError:
            return b""
        t = m.get("t") if isinstance(m, dict) else None
        if t == "raw":
            try:
                boot, seq = int(m["boot"]), int(m["seq"])
                data = base64.b64decode(m.get("d") or "", validate=True)
            except (KeyError, TypeError, ValueError):
                return b""
            return data if self.filter.accept(boot, seq) else b""
        if t in ("hello", "bridge"):
            self.bridge_online = bool(m.get("online"))
        return b""

    def close(self):
        if self.ws is not None:
            self.ws.close()
            self.ws = None
