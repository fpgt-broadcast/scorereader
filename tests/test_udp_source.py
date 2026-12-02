"""UDP source: the Daktronics All Sport Pro can send its TV feed / RTD data source over the network."""
import copy
import socket
import threading
import time

import pytest

import scorereader as sr


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_udp_source_decodes_rtd_datagrams():
    cfg = copy.deepcopy(sr.DEFAULT_CONFIG)
    port = _free_udp_port()
    cfg["source"], cfg["udp"]["port"] = "udp", port
    dec, stop = sr.DaktronicsRTD(), threading.Event()
    rd = sr.Reader(cfg, dec, stop, sr.DaktronicsCurrentLoop())
    rd.start()
    try:
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        pk = sr.encode_rtd_packet(0, " 4:32") + sr.encode_rtd_packet(107, "  14  21")
        deadline = time.time() + 5
        out = {}
        while time.time() < deadline and out.get("clock") != "4:32":
            # a whole packet per datagram, and one split over two datagrams
            tx.sendto(pk[:7], ("127.0.0.1", port))
            tx.sendto(pk[7:], ("127.0.0.1", port))
            time.sleep(0.1)
            out = sr.SportMap(sr.FIELDS_PATH).extract("football", dec.snapshot())
        tx.close()
        assert (out["home_score"], out["guest_score"], out["clock"]) == ("14", "21", "4:32")
    finally:
        stop.set()
        rd.join(3)


def test_udp_socket_rejects_non_multicast_group():
    with pytest.raises(ValueError):
        sr.udp_socket(_free_udp_port(), "192.168.1.10")


def test_udp_settings_and_choices():
    assert sr.SETTINGS["udp.port"][2] == "port"
    assert sr.DEFAULT_CONFIG["udp"] == {"port": 0, "group": ""}
