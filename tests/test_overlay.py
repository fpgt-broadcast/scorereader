import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import overlay
import scorereader as sr
from test_settings import _free_port, make_app, on_disk, paths  # noqa: F401  (paths is a fixture)


@pytest.fixture
def server(paths):  # noqa: F811
    app = make_app(saved_over={"sport": "football", "teams": {"home_abbr": "PREP", "home_color": "#C8102E"}})
    app.data = app.build_data()
    port = _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), app.make_handler())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield app, f"http://127.0.0.1:{port}"
    srv.shutdown()


def test_overlay_page_and_data(server):
    app, base = server
    html = urllib.request.urlopen(base + "/overlay").read().decode()
    assert "/overlay/data.json" in html and "TOUCHDOWN" in html
    j = json.load(urllib.request.urlopen(base + "/overlay/data.json"))
    assert j["sport"] == "football"
    assert j["d"]["home_abbr"] == "PREP" and "down_distance" in j["d"]
    assert j["o"]["banner"] == "over" and j["o"]["show_timeouts"] is True


def test_overlay_fonts_are_served_from_a_fixed_list(server):
    _, base = server
    r = urllib.request.urlopen(base + "/overlay/fonts/barlow-condensed-700.woff2")
    assert r.headers["Content-Type"] == "font/woff2" and r.read(4) == b"wOF2"
    for bad in ("/overlay/fonts/..%2Fscorereader_config.json", "/overlay/fonts/../icon.png", "/overlay/fonts/x.woff2"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + bad)
        assert e.value.code == 404


def test_overlay_settings_apply_live_and_validate(paths):  # noqa: F811
    app = make_app()
    assert app.apply_settings({"overlay.banner": "tab", "overlay.position": "bottom", "overlay.size": "130",
                               "overlay.show_timeouts": False})["ok"]
    o = app.overlay_json()["o"]
    assert (o["banner"], o["position"], o["size"], o["show_timeouts"]) == ("tab", "bottom", 130, False)
    assert on_disk()["overlay"]["banner"] == "tab"
    assert not app.apply_settings({"overlay.banner": "sideways"})["ok"]
    assert not app.apply_settings({"overlay.size": 5})["ok"]
    assert not app.apply_settings({"overlay.text_color": "white"})["ok"]


def test_old_configs_get_overlay_defaults():
    cfg = sr.deep_merge(sr.DEFAULT_CONFIG, {"sport": "soccer"})
    assert cfg["overlay"] == overlay.DEFAULTS
    assert set(overlay.SETTINGS) <= set(sr.SETTINGS)
