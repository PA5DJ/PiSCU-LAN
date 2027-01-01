"""The BCD controller, against a serial port that is not there."""

import asyncio
from types import SimpleNamespace

import pytest

from piscu_lan.plugins import PluginError, bcd
from piscu_lan.plugins.base import Settings

from fake_switch import FakeMeister
from test_plugins import until
from test_switches import form, panel, quick, with_switch  # noqa: F401


def port(device, vid=0x2341, pid=0x43, serial="A1", location="1-1:1.0", description="Arduino Uno", interface=None):
    return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial, location=location, description=description, interface=interface, product=None)


ARDUINO = port("/dev/ttyACM0")
RADIO = [port("/dev/ttyUSB0", 0x10C4, 0xEA70, "R", "1-2:1.0", "CP2105 - Enhanced Com Port"),
         port("/dev/ttyUSB1", 0x10C4, 0xEA70, "R", "1-2:1.1", "CP2105 - Standard Com Port")]


class Serial:
    def __init__(self, says=b"READY\n"):
        self.says, self.wrote, self.closed, self.gone = says, [], False, False

    in_waiting = 0

    def read(self, size=1):
        if self.gone:
            raise OSError("gone")
        said, self.says = self.says, b""
        return said

    def write(self, data):
        if self.gone:
            raise OSError("gone")
        if data == b"HELLO\n":
            self.says = b"OK\n"
        self.wrote.append(data.decode().strip())

    def close(self):
        self.closed = True


@pytest.fixture
def plugged(monkeypatch):
    here = SimpleNamespace(ports=[ARDUINO, *RADIO], opened=[], says=b"READY\n")

    def open_(device):
        here.opened.append(device)
        here.serial = Serial(here.says)
        return here.serial

    monkeypatch.setattr(bcd, "_all", lambda: here.ports)
    monkeypatch.setattr(bcd, "_open", open_)
    monkeypatch.setattr(bcd, "READY_WAIT", 0.4)
    monkeypatch.setattr(bcd, "LOOK", 0.02)
    return here


def test_the_ports_of_the_radio_are_never_offered(plugged):
    assert [p["device"] for p in bcd.ports("auto")] == ["/dev/ttyACM0"]
    # A radio with other USB: its own port, and the others of the same device.
    plugged.ports = [port("/dev/ttyUSB3", 1, 2, "X", "1-3:1.0"), port("/dev/ttyUSB4", 1, 2, "X", "1-3:1.1"), port("/dev/ttyAMA0", None, None), ARDUINO]
    assert [p["device"] for p in bcd.ports("/dev/ttyUSB3")] == ["/dev/ttyACM0"]


def test_the_band_as_a_number():
    numbers = Settings().bcd_map
    assert [bcd.wish(hz, numbers, False) for hz in (None, 1_800_000, 14_350_000, 14_350_001, 1_299_000_000)] == [None, 1, 6, None, 15]
    assert bcd.wish(14_350_001, numbers, True) == 0 and bcd.wish(7_000_000, (0,) * 15, False) == 0


@pytest.mark.parametrize("says", [b"READY\n", b""])
def test_it_follows(tmp_path, plugged, says):
    plugged.says = says

    async def test(plugins, am):
        identity = bcd.ports("auto")[0]["id"]
        am.radio.hz = 14_074_000
        await plugins.change("meister", form(am))
        await until(lambda: am.selected[1] == 2)
        assert panel(plugins)["bcd"] is None
        await plugins.options("meister", {"bcd": True, "bcd_port": identity})
        await until(lambda: panel(plugins)["bcd"]["value"] == 6)
        ser = plugged.serial
        assert ser.wrote == ([] if says else ["HELLO"]) + ["SET 6"] and plugged.opened == ["/dev/ttyACM0"]
        # Not while transmitting.
        am.radio.why, am.radio.hz = "the radio is transmitting", 7_100_000
        await asyncio.sleep(0.2)
        assert ser.wrote[-1] == "SET 6"
        am.radio.why = ""
        await until(lambda: ser.wrote[-1] == "SET 4")
        # Another number for the band, without a new connection.
        await plugins.options("meister", {"bcd_map": [0, 0, 0, 9] + [0] * 11, "bcd_zero": True})
        await until(lambda: ser.wrote[-1] == "SET 9")
        am.radio.hz = 10_200_000
        await until(lambda: ser.wrote[-1] == "SET 0")
        assert len(plugged.opened) == 1 and len([c for c in am.commands if c == "info get"]) == 1
        # Pulled out, and another device gets its name.
        plugged.ports = [port("/dev/ttyACM0", serial="B2")]
        ser.gone = True
        await until(lambda: "not plugged in" in panel(plugins)["bcd"]["link"]["text"])
        assert ser.closed and len(plugged.opened) == 1
        plugged.ports = [port("/dev/ttyACM5")]
        await until(lambda: panel(plugins)["bcd"]["value"] == 0)
        assert plugged.opened[-1] == "/dev/ttyACM5"
        await plugins.act("meister", "bcd_connect", False)
        assert plugged.serial.closed and panel(plugins)["bcd"]["link"]["text"] == "Disconnected"
        await plugins.act("meister", "bcd_connect", True)
        await until(lambda: panel(plugins)["bcd"]["link"]["connected"])
        await plugins.options("meister", {"bcd": False})
        assert panel(plugins)["bcd"] is None and plugged.serial.closed
        with pytest.raises(PluginError):
            await plugins.act("meister", "bcd_connect", True)

    with_switch(tmp_path, test, fake=FakeMeister)


def test_switched_off_while_it_connects(tmp_path, plugged):
    plugged.says = b""

    async def test(plugins, am):
        await plugins.change("meister", form(am, bcd=True, bcd_port=bcd.ports("auto")[0]["id"]))
        await until(lambda: plugged.opened)
        await plugins.change("meister", {"on": False})
        assert plugged.serial.closed

    with_switch(tmp_path, test, fake=FakeMeister)
