"""The Pi's own Wi-Fi network, against a stand-in for NetworkManager with one radio."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from piscu_lan import hotspot, settings
from piscu_lan.hotspot import HOLD, RETRY, WAIT_NEW, WAIT_SAVED, Hotspot
from piscu_lan.network import HOTSPOT, Network, NetworkError

from test_web import with_app

ROOT = Path(__file__).parents[1]
FORM = {"ssid": "Home", "password": "12345678", "security": "WPA2", "method": "auto", "connect": True}
UUID = "44444444-4444-4444-4444-444444444444"


class FakePi:
    """A Pi with a cable port and Wi-Fi, as nmcli shows it."""

    def __init__(self):
        self.now = 0.0
        self.calls = []
        self.cable = "unavailable"  # state
        self.cable_address = ""
        self.radio = "disconnected"  # state without a connection
        self.wifi = ""  # the connection in use
        self.saved = {}  # name: ssid
        self.password_ok = True
        self.start_fails = False
        self.station = False

    def sleep(self, seconds):
        self.now += seconds
        if hotspot.RADIO_REQUEST.exists():  # systemd
            hotspot.RADIO_REQUEST.unlink()
            self.radio = "disconnected"

    def __call__(self, *args, timeout=0):
        text = " ".join(args)
        self.calls.append(text)
        names = [*self.saved]
        if "device status" in text:
            state = "connected" if self.wifi else self.radio
            return f"eth0:ethernet:{self.cable}:\nwlan0:wifi:{state}:{self.wifi}\n"
        if "device show eth0" in text:
            return f"IP4.ADDRESS[1]:{self.cable_address}\n" if self.cable_address else ""
        if "device show wlan0" in text:
            return "IP4.ADDRESS[1]:10.42.0.1/24\n" if self.wifi else ""
        if "-f NAME,TYPE connection show" in text:
            return "cable:802-3-ethernet\n" + "".join(f"{n}:802-11-wireless\n" for n in names)
        if "-f NAME connection show" in text:
            return "".join(f"{n}\n" for n in ["cable", *names])
        if "connection show" in text:
            return ""
        if "wifi list" in text:
            if self.wifi == HOTSPOT or self.radio == "unavailable":
                raise NetworkError("Scanning not allowed")
            return "Home:70:WPA2\nOther:40:WPA2\n"
        if "connection add" in text:
            self.saved[args[args.index("con-name") + 1]] = args[args.index("ssid") + 1]
            return f"Connection 'x' ({UUID}) successfully added.\n"
        if "connection up" in text:
            name = args[-1] if args[-2] == "id" else [n for n in names if n != HOTSPOT][-1]
            if self.start_fails if name == HOTSPOT else not self.password_ok:
                raise NetworkError("Secrets were required, but not provided.")
            self.wifi = name
        if "connection delete" in text:
            name = args[-1] if args[-2] == "id" else [n for n in names if n != HOTSPOT][-1]
            del self.saved[name]
            self.wifi = "" if self.wifi == name else self.wifi
        if text.startswith("iw "):
            return "Station aa:bb:cc:dd:ee:ff (on wlan0)\n" if self.station else ""
        return ""


@pytest.fixture
def pi(monkeypatch, tmp_path):
    monkeypatch.setattr(Network, "available", staticmethod(lambda: True))
    monkeypatch.setattr(Network, "country", staticmethod(lambda: "NL"))
    monkeypatch.setattr(hotspot, "PASSWORD_FILE", tmp_path / "piscu-lan-hotspot.txt")
    monkeypatch.setattr(hotspot, "RADIO_REQUEST", tmp_path / "request")
    monkeypatch.setattr(hotspot, "SERIAL", tmp_path / "serial")
    (tmp_path / "serial").write_text("10000000abcd4f2a\0")
    return FakePi()


@pytest.fixture
def spot(pi):
    return Hotspot(Network(pi, clock=lambda: pi.now), clock=lambda: pi.now, sleep=pi.sleep)


def after(pi, spot, seconds, allowed=True):
    pi.now += seconds
    spot.tick(allowed)
    return pi.wifi == HOTSPOT


def test_comes_after_a_while_without_a_network(pi, spot):
    assert not after(pi, spot, 5) and not after(pi, spot, WAIT_NEW - 1)
    assert after(pi, spot, 1) and spot.active
    add = next(c for c in pi.calls if "connection add" in c)
    for part in ("save no", "ssid PiSCU-LAN-4f2a", "wifi.mode ap", "wifi-sec.psk pisculan", "ipv4.method shared", "autoconnect no"):
        assert part in add
    assert [n["ssid"] for n in spot.seen] == ["Home", "Other"]  # looked first: later it cannot


def test_a_cable_without_an_address_is_no_network(pi, spot):
    pi.cable, pi.cable_address = "connecting (getting IP configuration)", "169.254.1.1/16"
    after(pi, spot, 0)
    assert after(pi, spot, WAIT_NEW)


@pytest.mark.parametrize("state, address", [("connected", ""), ("unmanaged", "192.168.1.5/24")])
def test_goes_when_there_is_a_cable(pi, spot, state, address):
    after(pi, spot, 0)
    assert after(pi, spot, WAIT_NEW)
    pi.cable, pi.cable_address = state, address
    assert not after(pi, spot, 15) and not spot.active and pi.saved == {}
    for _ in range(20):
        assert not after(pi, spot, 60)


def test_not_when_not_allowed_or_without_wifi(pi, spot):
    after(pi, spot, 0, allowed=False)
    assert not after(pi, spot, 1000, allowed=False)
    pi.radio = "unmanaged"
    after(pi, spot, 0)
    assert not after(pi, spot, 1000)
    pi.radio = "disconnected"
    assert not after(pi, spot, 0)  # the waiting starts here
    assert after(pi, spot, WAIT_NEW)
    assert not after(pi, spot, 15, allowed=False)


def test_not_during_a_network_change_that_waits_for_an_answer(pi, spot):
    after(pi, spot, 0)
    spot.network._checkpoint, spot.network._until = "/x", 1000.0
    assert not after(pi, spot, WAIT_NEW)


def test_saved_networks_are_tried_now_and_then(pi, spot):
    pi.saved["PiSCU-LAN Home"] = "Home"
    after(pi, spot, 0)
    assert not after(pi, spot, WAIT_SAVED - 1)
    assert after(pi, spot, 1)
    pi.station = True
    assert after(pi, spot, HOLD * 3)  # somebody is on it
    pi.station = False
    assert not after(pi, spot, 15)
    assert not after(pi, spot, 0) and not after(pi, spot, RETRY - 1)
    assert after(pi, spot, 1)
    assert not after(pi, spot, HOLD)
    pi.wifi = "PiSCU-LAN Home"  # NetworkManager found it
    for _ in range(20):
        assert not after(pi, spot, 60)


def test_without_saved_networks_it_stays(pi, spot):
    after(pi, spot, 0)
    for _ in range(20):
        assert after(pi, spot, 60)


def test_wifi_that_is_off_is_switched_on(pi, spot):
    pi.radio = "unavailable"
    after(pi, spot, 0)
    assert after(pi, spot, WAIT_NEW)


def test_failure_leaves_nothing_and_is_tried_again_later(pi, spot):
    after(pi, spot, 0)
    pi.start_fails = True
    with pytest.raises(NetworkError):
        after(pi, spot, WAIT_NEW)
    assert pi.saved == {} and not spot.active
    pi.start_fails = False
    assert not after(pi, spot, 15)
    assert after(pi, spot, WAIT_NEW)


def test_left_by_an_earlier_run(pi, spot):
    pi.saved[HOTSPOT], pi.wifi = "PiSCU-LAN-4f2a", HOTSPOT
    assert after(pi, spot, 0) and spot.active
    pi.cable = "connected"
    assert not after(pi, spot, 15)


def test_joining_a_network(pi, spot):
    after(pi, spot, 0)
    after(pi, spot, WAIT_NEW)
    spot.join(FORM)
    assert pi.wifi == "PiSCU-LAN Home" and HOTSPOT not in pi.saved and not spot.active and not spot.error


def test_joining_fails_and_the_hotspot_comes_back(pi, spot):
    after(pi, spot, 0)
    after(pi, spot, WAIT_NEW)
    pi.password_ok = False
    spot.join(FORM)
    assert pi.wifi == HOTSPOT and list(pi.saved) == [HOTSPOT] and spot.active
    assert "cannot connect to Home" in spot.error and "12345678" not in spot.error
    pi.password_ok = True
    spot.join(FORM)
    assert pi.wifi == "PiSCU-LAN Home" and not spot.error


def test_own_password(pi):
    assert hotspot.password() == "pisculan"
    hotspot.PASSWORD_FILE.write_bytes(b"\xef\xbb\xbfmy own secret\r\n")  # as Windows' Notepad may do
    assert hotspot.password() == "my own secret"
    for wrong in (b"", b"short", "wachtwoord\u00e9".encode(), b"\xff\xfe\x00"):
        hotspot.PASSWORD_FILE.write_bytes(wrong)
        with pytest.raises(NetworkError, match="piscu-lan-hotspot.txt"):
            hotspot.password()


def test_name(pi):
    assert hotspot.name() == "PiSCU-LAN-4f2a"
    hotspot.SERIAL.unlink()
    assert hotspot.name() == "PiSCU-LAN"


def test_in_the_web_interface(pi, spot, tmp_path, monkeypatch):
    async def test(app, browser, path):
        app.network, app.hotspot = spot.network, spot
        after(pi, spot, 0)
        after(pi, spot, WAIT_NEW)
        assert (await browser("/api/state"))[1]["hotspot"] is True
        assert (await browser("/api/hotspot", {"on": False}))[0] == 401
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        net = (await browser("/api/network"))[1]
        assert net["hotspot"] == {
            "on": True, "active": True, "ssid": "PiSCU-LAN-4f2a", "address": "10.42.0.1", "error": "",
        }  # fmt: skip
        assert [n["ssid"] for n in (await browser("/api/wifi/scan"))[1]["networks"]] == ["Home", "Other"]
        # What is wrong at once is said at once, and the hotspot stays.
        assert (await browser("/api/wifi/add", FORM | {"password": "short"}))[0] == 400
        monkeypatch.setattr(Network, "country", staticmethod(lambda: ""))
        assert "country" in (await browser("/api/wifi/add", FORM))[1]["error"]
        monkeypatch.setattr(Network, "country", staticmethod(lambda: "NL"))
        assert pi.wifi == HOTSPOT
        assert await browser("/api/wifi/add", FORM) == (200, {"joining": True})
        assert pi.wifi == HOTSPOT  # the answer goes first
        assert (await browser("/api/wifi/add", FORM))[0] == 409
        await app._joining
        assert pi.wifi == "PiSCU-LAN Home"
        assert (await browser("/api/hotspot", {"on": "no"}))[0] == 400
        assert await browser("/api/hotspot", {"on": False}) == (200, {})
        assert "[hotspot]\nenabled = false" in path.read_text() and not app._hotspot_allowed()

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_no_hotspot_when_the_time_for_the_setup_is_over(tmp_path, monkeypatch):
    async def test(app, browser, path):
        monkeypatch.setattr(type(app), "setup", property(lambda self: "open"))
        assert app._hotspot_allowed()
        monkeypatch.setattr(type(app), "setup", property(lambda self: "closed"))
        assert not app._hotspot_allowed()
        app._log_in()  # somebody who is still in the wizard
        assert app._hotspot_allowed()
        app.logins = {key: (time.time() - 1, user) for key, (_, user) in app.logins.items()}  # that login ended
        assert not app._hotspot_allowed()

    with_app(tmp_path, test, "[web]\nsetup_minutes = 30\n")


def test_reset_keeps_the_choice():
    assert settings.reset({"hotspot": {"enabled": False}}, "1")["hotspot"] == {"enabled": False}
    assert "hotspot" not in settings.reset({}, "1")


@pytest.mark.skipif(os.name == "nt" or shutil.which("sh") is None, reason="needs a Unix shell")
def test_firewall_script(tmp_path):
    """With a stand-in for nft that keeps what it is told."""
    log = tmp_path / "log"
    nft = tmp_path / "nft"
    nft.write_text(f'#!/bin/sh\necho "$@" >> {log}\n[ "$1" != -f ] || cat >> {log}\n[ "$1" != list ] || echo \'iifname "wlan0"\'\n')
    nft.chmod(0o755)
    (tmp_path / "c.toml").write_text('[network]\nport = 1\n[web]\nbind = "x"\nport = 8080\n[radio]\nport = 5\n')

    def run(name, *args):
        log.write_text("")
        env = os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}", "CONNECTION_ID": name, "PISCU_CONFIG": str(tmp_path / "c.toml")}
        subprocess.run(["sh", ROOT / "deploy" / "piscu-lan-hotspot.sh", *args], env=env, check=True)
        return log.read_text()

    rules = run(HOTSPOT, "wlan0", "pre-up")
    assert "tcp dport { 53, 8080 } accept" in rules and 'iifname != "wlan0" accept' in rules
    for https, ports in ((8443, "8080, 8443"), (0, "8080")):
        (tmp_path / "c.toml").write_text(f"[web]\nport = 8080\nhttps_port = {https}\n[radio]\nport = 5\n")
        assert f"tcp dport {{ 53, {ports} }} accept" in run(HOTSPOT, "wlan0", "pre-up")
    assert "delete table" in run(HOTSPOT, "wlan0", "down")
    assert "delete table" in run("Home", "wlan0", "up")
    assert "delete table" not in run("Home", "eth0", "up")
