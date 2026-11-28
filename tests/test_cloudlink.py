"""ScoreBridge Cloud source (cloudlink.py): WebSocket client, relay message handling, Reader integration."""

import base64
import hashlib
import json
import socket
import struct
import threading
import time

import pytest

import cloudlink
import scorereader as sr

TOKEN = "sbc_" + "A" * 43
BRIDGE = "sb-a8032a123456"


def frame(op, payload: bytes, fin=True):
    n = len(payload)
    hdr = bytes([(0x80 if fin else 0) | op])
    hdr += bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n)
    return hdr + payload


def raw_msg(boot, seq, data):
    return frame(1, json.dumps({"t": "raw", "boot": boot, "seq": seq, "d": base64.b64encode(data).decode()}).encode())


class FakeRelay(threading.Thread):
    """One-connection WebSocket server that behaves like the cloud relay."""

    def __init__(self, script, status="101 Switching Protocols"):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.script, self.status = script, status
        self.request = b""
        self.received = []
        self.start()

    def run(self):
        c, _ = self.srv.accept()
        c.settimeout(5)
        while b"\r\n\r\n" not in self.request:
            self.request += c.recv(4096)
        key = [l.split(b":", 1)[1].strip() for l in self.request.split(b"\r\n") if l.lower().startswith(
            b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC11B65").digest())
        c.sendall(b"HTTP/1.1 " + self.status.encode() + b"\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        if not self.status.startswith("101"):
            c.close()
            return
        # read what the client sends (masked frames) while the script plays, so nothing is lost when the
        # client closes first (Windows discards unread data on a reset)
        reader = threading.Thread(target=self._collect, args=(c,), daemon=True)
        reader.start()
        for step in self.script:
            if isinstance(step, (int, float)):
                time.sleep(step)
            else:
                c.sendall(step)
        reader.join(2)
        c.close()

    def _collect(self, c):
        buf = b""
        c.settimeout(0.2)
        end = time.time() + 1.5
        while time.time() < end:
            try:
                d = c.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not d:
                break
            buf += d
            while len(buf) >= 6 and len(buf) >= 6 + (buf[1] & 0x7F):
                n = buf[1] & 0x7F
                mask, body = buf[2:6], buf[6:6 + n]
                self.received.append((buf[0] & 0x0F, bytes(b ^ mask[i & 3] for i, b in enumerate(body))))
                buf = buf[6 + n:]


def test_clean_bridge():
    assert cloudlink.clean_bridge("SB-A8032A123456") == BRIDGE
    assert cloudlink.clean_bridge("a8:03:2a:12:34:56") == BRIDGE
    assert cloudlink.clean_bridge("sb-123") == ""


def test_seq_filter():
    f = cloudlink.SeqFilter()
    assert f.accept(1, 5) and f.accept(1, 6) and not f.accept(1, 6) and not f.accept(1, 4)
    assert f.accept(2, 1)  # the bridge restarted
    assert f.dropped == 2


def test_refuses_plain_ws_to_the_internet():
    with pytest.raises(cloudlink.CloudError, match="wss"):
        cloudlink.WebSocket.connect("ws://relay.example.com/", {})


def test_needs_bridge_and_token():
    with pytest.raises(cloudlink.CloudError, match="cloud.bridge"):
        cloudlink.CloudSource("", "", TOKEN).check()
    with pytest.raises(cloudlink.CloudError, match="token"):
        cloudlink.CloudSource("", BRIDGE, "").check()


def test_relay_messages():
    part = raw_msg(1, 3, b"\x03\x04")
    relay = FakeRelay([
        frame(1, b'{"t":"hello","bridge":"sb-a8032a123456","online":true,"fw":"1.2.0","last_seen":0}'),
        raw_msg(1, 2, b"\x55\xaa"),
        raw_msg(1, 1, b"LATE"),                 # arrived out of order: dropped
        frame(9, b"hi"),                        # ping: answered with a pong
        part[:2] + part[2:10], 0.1, part[10:],  # one message split across TCP reads
        frame(1, b'{"t":"bridge","online":false}'),
        frame(1, b"not json"),
    ])
    src = cloudlink.CloudSource(f"ws://127.0.0.1:{relay.port}", BRIDGE, TOKEN, user_agent="test")
    src.connect()
    got = b""
    for _ in range(30):
        got += src.poll()
        if src.bridge_online is False:
            break
    src.close()
    relay.join(3)
    assert got == b"\x55\xaa\x03\x04"
    assert src.filter.dropped == 1 and src.bridge_online is False
    req = relay.request.decode()
    assert f"GET /?bridge={BRIDGE} HTTP/1.1" in req
    assert f"Authorization: Bearer {TOKEN}" in req and TOKEN not in req.split("\r\n")[0]
    kinds = [k for k, _ in relay.received]
    assert 0xA in kinds  # pong
    assert json.loads(relay.received[0][1]) == {"t": "hello"}


def test_relay_refusal_is_readable():
    relay = FakeRelay([], status="403 Forbidden")
    with pytest.raises(cloudlink.CloudError, match="paired to your account"):
        cloudlink.CloudSource(f"ws://127.0.0.1:{relay.port}", BRIDGE, TOKEN).connect()


def test_reader_cloud_source_feeds_decoder():
    relay = FakeRelay([frame(1, b'{"t":"hello","online":true}'), raw_msg(9, 1, b"abc"), raw_msg(9, 2, b"def"), 1.0])

    class Dec:
        data = b""

        def feed(self, d):
            Dec.data += d

    cfg = sr.deep_merge(sr.DEFAULT_CONFIG, {"source": "cloud", "record_raw": False,
                                            "cloud": {"url": f"ws://127.0.0.1:{relay.port}", "bridge": BRIDGE,
                                                      "token": TOKEN}})
    stop = threading.Event()
    r = sr.Reader(cfg, Dec(), stop)
    r.start()
    for _ in range(40):
        if Dec.data == b"abcdef":
            break
        time.sleep(0.05)
    stop.set()
    r.join(3)
    assert Dec.data == b"abcdef"


def test_bridge_setting_is_checked():
    assert sr.coerce_setting("cloud.bridge", " SB-A8032A123456 ", {}) == BRIDGE
    assert sr.coerce_setting("cloud.bridge", "", {}) == ""
    with pytest.raises(ValueError):
        sr.coerce_setting("cloud.bridge", "nope", {})
