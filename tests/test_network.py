"""Network settings, against a stand-in for nmcli."""

import pytest

from piscu_lan import network
from piscu_lan.network import Network, NetworkError, ip_settings, split_terse, wifi_security

WIRED = "11111111-1111-1111-1111-111111111111"
HOME = "22222222-2222-2222-2222-222222222222"
CLUB = "33333333-3333-3333-3333-333333333333"
NEW = "44444444-4444-4444-4444-444444444444"
FIXED = {"method": "manual", "address": "192.168.1.50", "netmask": "255.255.255.0", "gateway": "192.168.1.1", "dns": "1.1.1.1, 9.9.9.9"}


class FakeNmcli:
    def __init__(self):
        self.calls = []
        self.fail_up = False

    def __call__(self, *args, timeout=0):
        text = " ".join(args)
        if text.endswith("AUTOCONNECT-PRIORITY,DEVICE connection show"):
            return (
                f"{WIRED}:802-3-ethernet:0:eth0\n{HOME}:802-11-wireless:1:\n{CLUB}:802-11-wireless:5:wlan0\n"
                "x:loopback:0:lo\n"
            )
        if "connection show uuid" in text:
            if args[-1] == WIRED:
                return (
                    "ipv4.method:manual\nipv4.addresses:192.168.1.9/24\nipv4.gateway:192.168.1.1\n"
                    "ipv4.dns:1.1.1.1,8.8.8.8\nconnection.interface-name:\n"
                )
            ssid = "Home: 2\\4 GHz" if args[-1] == HOME else "Club"
            return f"ipv4.method:auto\nipv4.addresses:\nipv4.gateway:\nipv4.dns:\n802-11-wireless.ssid:{ssid}\n"
        if "device status" in text:
            return "eth0:ethernet:connected:cable\nwlan0:wifi:connected:Club\nlo:loopback:connected (externally):lo\n"
        if "device show" in text:
            return "IP4.ADDRESS[1]:192.168.1.9/24\nIP4.ADDRESS[2]:10.0.0.1/8\nIP4.GATEWAY:192.168.1.1\n"
        if "wifi list" in text:
            return "Club:40:WPA2\nClub:70:WPA2\n:90:WPA2\nOpen\\:one:80:\nNew:55:WPA3\n"
        self.calls.append(text)
        if "CheckpointCreate" in text:
            return 'o "/org/freedesktop/NetworkManager/Checkpoint/1"\n'
        if "connection add" in text:
            return f"Connection 'x' ({NEW}) successfully added.\n"
        if "connection up" in text and self.fail_up:
            raise NetworkError("Secrets were required, but not provided.")
        return ""


@pytest.fixture
def nm(monkeypatch):
    monkeypatch.setattr(Network, "available", staticmethod(lambda: True))
    nm = Network(FakeNmcli())
    nm.now = 0.0
    nm.clock = lambda: nm.now
    return nm


def test_terse_fields():
    assert split_terse(r"a\:b::c\\:") == ["a:b", "", r"c" + "\\", ""]


def test_overview(nm):
    o = nm.overview()
    assert [(d["name"], d["address"]) for d in o["devices"]] == [("eth0", "192.168.1.9"), ("wlan0", "192.168.1.9")]
    w = o["wired"]
    assert (w["uuid"], w["method"], w["address"], w["netmask"], w["gateway"], w["dns"]) == (
        WIRED, "manual", "192.168.1.9", "255.255.255.0", "192.168.1.1", "1.1.1.1 8.8.8.8",
    )  # fmt: skip
    assert [p["ssid"] for p in o["wifi"]] == ["Club", "Home: 2\\4 GHz"]  # in order of preference


def test_scan(nm):
    assert [(n["ssid"], n["signal"], n["security"]) for n in nm.scan()] == [
        ("Open:one", 80, ""), ("Club", 70, "WPA2"), ("New", 55, "WPA3"),
    ]  # fmt: skip


def test_ip_settings():
    assert ip_settings(FIXED)[1::2] == ["manual", "192.168.1.50/24", "192.168.1.1", "1.1.1.1 9.9.9.9"]
    assert ip_settings(FIXED | {"netmask": "16", "gateway": "", "dns": ""})[1::2] == ["manual", "192.168.1.50/16", "", ""]
    assert ip_settings({"method": "auto", "address": "junk"})[1::2] == ["auto", "", "", ""]


@pytest.mark.parametrize(
    "wrong",
    [
        {"address": "192.168.1"},
        {"address": "192.168.1.0"},
        {"address": "192.168.1.255"},
        {"address": "127.0.0.1"},
        {"netmask": "255.0.255.0"},
        {"netmask": "32"},
        {"gateway": "192.168.2.1"},
        {"gateway": "192.168.1.50"},
        {"dns": "dns.example"},
        {"method": "other"},
    ],
)
def test_wrong_ip_settings(wrong):
    with pytest.raises(NetworkError):
        ip_settings(FIXED | wrong)


def test_wifi_security():
    assert wifi_security({"security": "WPA1 WPA2", "password": "12345678"})[1] == "wpa-psk"
    assert wifi_security({"security": "WPA2 WPA3", "password": "12345678"})[1] == "wpa-psk"
    assert wifi_security({"security": "WPA3", "password": "12345678"})[1] == "sae"
    assert wifi_security({"security": ""}) == []
    for form in ({"security": "WPA2"}, {"password": "short"}, {"security": "WPA2 802.1X", "password": "12345678"}):
        with pytest.raises(NetworkError):
            wifi_security(form)


def test_fixed_address_is_made_under_a_checkpoint(nm):
    apply = nm.set_ip(WIRED, FIXED)
    assert len(nm.run.calls) == 1 and "CheckpointCreate aouu 0 180 0" in nm.run.calls[0]
    assert nm.confirm_seconds() == 180
    with pytest.raises(NetworkError, match="first confirm"):
        nm.set_ip(WIRED, FIXED)
    apply()
    assert f"connection modify uuid {WIRED} ipv4.method manual ipv4.addresses 192.168.1.50/24" in nm.run.calls[1]
    assert f"connection up uuid {WIRED}" in nm.run.calls[2]
    nm.now = 100
    nm.keep()
    assert nm.run.calls[3].endswith("CheckpointDestroy o /org/freedesktop/NetworkManager/Checkpoint/1")
    assert nm.confirm_seconds() == 0


def test_change_that_fails_or_is_not_confirmed(nm):
    nm.run.fail_up = True
    nm.set_ip(WIRED, FIXED)()
    assert "CheckpointRollback" in nm.run.calls[-1] and nm.confirm_seconds() == 0
    nm.run.fail_up = False
    nm.set_ip(WIRED, FIXED)()
    assert not nm.undone()
    nm.now = 181  # NetworkManager has undone it by itself
    with pytest.raises(NetworkError, match="old settings are back"):
        nm.keep()
    assert nm.undone() and not nm.undone()  # told once
    nm.set_ip(WIRED, {"method": "auto"})  # and a new change is possible


def test_bad_form_changes_nothing(nm):
    with pytest.raises(NetworkError):
        nm.set_ip(WIRED, FIXED | {"gateway": "1.2.3.4"})
    with pytest.raises(NetworkError):
        nm.set_ip("no such uuid", FIXED)
    with pytest.raises(NetworkError):
        nm.add_wifi({"ssid": "", "method": "auto"})
    with pytest.raises(NetworkError):
        nm.forget_wifi(WIRED)  # only Wi-Fi can be forgotten
    assert nm.run.calls == []


def test_wifi_that_is_not_in_use_needs_no_checkpoint(nm):
    nm.set_ip(HOME, FIXED)()
    assert len(nm.run.calls) == 1 and "modify uuid " + HOME in nm.run.calls[0]


def test_add_wifi(nm):
    nm.add_wifi({"ssid": "New", "password": "12345678", "security": "WPA2", "method": "auto", "connect": True})
    add, up, auto = nm.run.calls
    assert "ssid New autoconnect no connection.autoconnect-priority 0" in add and "wifi-sec.psk 12345678" in add
    assert f"up uuid {NEW}" in up and auto.endswith("connection.autoconnect yes")


def test_replacing_a_network_removes_the_old_one_last(nm):
    nm.add_wifi({"ssid": "Club", "password": "12345678", "method": "auto"})
    assert "autoconnect-priority 5" in nm.run.calls[0]
    assert nm.run.calls[-1].endswith(f"delete uuid {CLUB}")


def test_wrong_wifi_password_is_not_kept(nm):
    nm.run.fail_up = True
    with pytest.raises(NetworkError, match="cannot connect to Club"):
        nm.add_wifi({"ssid": "Club", "password": "12345678", "method": "auto", "connect": True})
    assert nm.run.calls[-1].endswith(f"delete uuid {NEW}")  # and Club's old settings stay


def test_order_and_forget(nm):
    nm.order_wifi([HOME, CLUB])
    assert [c.split("uuid ")[1] for c in nm.run.calls] == [
        f"{HOME} connection.autoconnect-priority 2", f"{CLUB} connection.autoconnect-priority 1",
    ]  # fmt: skip
    with pytest.raises(NetworkError):
        nm.order_wifi([HOME])
    nm.forget_wifi(HOME)
    assert nm.run.calls[-1].endswith(f"delete uuid {HOME}")


def test_country(nm, tmp_path, monkeypatch):
    monkeypatch.setattr(network, "CMDLINE", tmp_path / "cmdline.txt")
    monkeypatch.setattr(network, "REGDOM", tmp_path / "regdom")
    (tmp_path / "regdom").write_text("00\n")
    assert nm.country() == ""
    (tmp_path / "cmdline.txt").write_text("root=x cfg80211.ieee80211_regdom=NL quiet\n")
    assert nm.country() == "NL"
    table = tmp_path / "iso3166.tab"
    table.write_text("# comment\nNL\tNetherlands\nBE\tBelgium\n")
    monkeypatch.setattr(network, "COUNTRIES", table)
    monkeypatch.setattr(network, "COUNTRY_REQUEST", tmp_path / "wifi-country")
    assert nm.countries() == [["BE", "Belgium"], ["NL", "Netherlands"]]
    nm.set_country("NL")
    assert (tmp_path / "wifi-country").read_text() == "NL"
    for wrong in ("XX", "nl", "", None, "NL; reboot"):
        with pytest.raises(NetworkError):
            nm.set_country(wrong)


def test_own_addresses(tmp_path, monkeypatch):
    for name in ("eth0/device", "wlan0/device", "wlan0/wireless", "eth1/device", "docker0", "lo"):
        (tmp_path / name).mkdir(parents=True)
    monkeypatch.setattr(network, "INTERFACES", tmp_path)
    have = {"wlan0": "192.168.1.21", "eth1": "192.168.1.20", "docker0": "172.17.0.1", "lo": "127.0.0.1"}
    assert network.addresses(lambda name: have.get(name, "")) == [
        {"type": "ethernet", "address": "192.168.1.20"}, {"type": "wifi", "address": "192.168.1.21"}]
    assert network.addresses(lambda name: "") == []


def test_password_is_not_in_the_error():
    with pytest.raises(NetworkError) as e:
        network.run_command("no-such-program", "secret-password")
    assert "secret" not in str(e.value) and e.value.__suppress_context__
