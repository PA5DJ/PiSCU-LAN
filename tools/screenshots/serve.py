"""The web interface with a simulated radio and example data, for the screenshots in docs/images.

Runs on any computer: the parts that need a Raspberry Pi (the Pi model, the network, Bluetooth,
SSH, updates) answer with fixed example values. Started by shoot.py; by hand:

    .venv/bin/python tools/screenshots/serve.py WORKDIR [MODEL [plugins]]

With a MODEL, such as FTDX101MP, it is already set up for that radio: no wizard, and a login of its own
(ACCOUNT below), for this example server only. With "plugins" it also has an antenna switch.
"""

import asyncio
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import ft8  # noqa: E402
from fake_rotor import FakeRotor  # noqa: E402
from fake_spe import FakeSpe  # noqa: E402
from fake_switch import FakeMeister  # noqa: E402
from test_voacap_engine import DATA, build as build_voacap  # noqa: E402
from sql_server import Database, Server  # noqa: E402

from piscu_lan import clock, detect, settings, ssh
from piscu_lan.audio import SimulatedAudio, WavFileSink
from piscu_lan.cat import SimulatedRadio
from piscu_lan.plugins import bcd, dashboard, gs232, spe
from piscu_lan.protocol.messages import SCOPE_LAYOUTS
from piscu_lan.scope import SimulatedScope
from piscu_lan.server.udp import ScuLanServer
from piscu_lan.web import app as web_app
from piscu_lan.web.app import WebApp
from piscu_lan.web.digi import Digi
from piscu_lan.web.http import Response
from piscu_lan.web.voacap import Voacap

PORT = 8090
HOSTNAME = "piscu-lan"
CONFIG = f"""\
[web]
port = {PORT}
bind = "127.0.0.1"
setup_minutes = 30
"""

ACCOUNT = ("operator", "a long password")

log = logging.getLogger("piscu_lan")

# A Raspberry Pi 5 with Bluetooth, started a minute ago: the wizard is open without a code.
detect.pi_model = lambda: "Raspberry Pi 5 Model B Rev 1.0"
detect.has_bluetooth = lambda: True
_started = time.monotonic()
web_app.time = SimpleNamespace(monotonic=lambda: time.monotonic() - _started + 60.0, time=time.time)

WIFI = [
    {"uuid": "home", "ssid": "Shack", "priority": 2},
    {"uuid": "club", "ssid": "Club station", "priority": 1},
]


def wifi(p: dict) -> dict:
    return {"type": "wifi", "device": "", "interface": "", "method": "auto", "address": "",
            "netmask": "255.255.255.0", "gateway": "", "dns": ""} | p


NETWORK = {
    "available": True,
    "devices": [
        {"name": "eth0", "type": "ethernet", "state": "connected", "address": "192.168.1.50",
         "netmask": "255.255.255.0", "gateway": "192.168.1.1"},
        {"name": "wlan0", "type": "wifi", "state": "disconnected", "address": "", "netmask": "", "gateway": ""},
    ],
    "wired": {"uuid": "cable", "type": "ethernet", "priority": 0, "device": "eth0", "interface": "eth0",
              "ssid": "", "method": "auto", "address": "", "netmask": "255.255.255.0", "gateway": "", "dns": ""},
    "wifi": [wifi(p) for p in WIFI],
    "country": "NL",
    "countries": [["BE", "Belgium"], ["DE", "Germany"], ["NL", "Netherlands"], ["GB", "United Kingdom"]],
    "hostname": HOSTNAME,
    "hotspot": {"on": True, "active": False, "ssid": "PiSCU-LAN-4f2a", "address": "10.42.0.1", "error": ""},
}
SCAN = [{"ssid": "Shack", "signal": 82, "security": "WPA2"}, {"ssid": "Neighbours", "signal": 40, "security": "WPA2"}]
BLUETOOTH = {
    "enabled": True,
    "problem": "",
    "name": HOSTNAME,
    "pairing": 154,
    "question": {"name": "Shack laptop", "code": "482913"},
    "devices": [{"address": "AA:BB:CC:DD:EE:01", "name": "Tablet", "connected": False}],
}
UPDATE = {"installed": "8b7578eea83abe5f5e32d989c1d862dbc99106e4",
          "newest": "6bae0b7c0ffee0000000000000000000000000000", "possible": True}
FOUND = {"port": "/dev/ttyUSB0", "baudrate": 38400, "id": "0761", "model": "FTDX10"}


# The Pi's clock, set over the network.
clock.is_set = lambda: True
clock.state = lambda: {"how": "network", "server": "2.debian.pool.ntp.org", "offset": 0.0021, "checked": time.time() - 540,
                       "own": "", "now": time.time()}

STATION = {"name": "Home", "station": "PA0TST", "locator": "JO22TC"}
QSOS = (  # when, callsign, name, QTH, country, CQ and ITU zone, MHz, mode, sent, received, locator
    ("20261230 194512", "K9XYZ", "Bob", "Chicago", "United States", 4, 8, 14.0762, "FT8", "-08", "-12", "EN61"),
    ("20261230 193015", "EA0ZZ", "Carmen", "Madrid", "Spain", 14, 37, 14.0751, "FT8", "+02", "-05", "IN80"),
    ("20261230 162210", "G0AAA", "Peter", "London", "England", 14, 27, 7.115, "SSB LSB", "59", "57", "IO91"),
    ("20261229 201133", "DL0TST", "Hans", "Berlin", "Fed. Rep. of Germany", 14, 28, 3.573, "FT8", "-01", "-03", "JO62"),
    ("20261229 154801", "JA0TST", "Kenji", "Nagano", "Japan", 25, 45, 21.0742, "FT8", "-17", "-19", "PM96"),
    ("20261229 113040", "OH0TT", "Mika", "Mariehamn", "Aland Islands", 15, 18, 14.025, "CW", "599", "579", "JP90"),
    ("20261228 184500", "I0TST", "Marco", "Rome", "Italy", 15, 28, 14.2725, "SSB USB", "59", "59", "JN61"),
    ("20261228 101230", "SM0TST", "Lars", "Stockholm", "Sweden", 14, 18, 10.1364, "FT8", "-06", "-10", "JO89"),
)


def adif(q: tuple) -> str:
    mode, _, submode = q[8].partition(" ")
    fields = {"QSO_DATE": q[0][:8], "TIME_ON": q[0][9:], "CALL": q[1], "NAME": q[2], "QTH": q[3], "COUNTRY": q[4], "CQZ": q[5], "ITUZ": q[6],
              "FREQ": q[7], "BAND": {3: "80m", 7: "40m", 10: "30m", 14: "20m", 21: "15m"}[int(q[7])], "MODE": mode, "SUBMODE": submode,
              "RST_SENT": q[9], "RST_RCVD": q[10], "GRIDSQUARE": q[11]}  # fmt: skip
    return "".join(f"<{tag}:{len(str(value))}>{value}" for tag, value in fields.items()) + "<EOR>\n"


def database(call: str, qsos: int, contest: bool = False) -> Database:
    base = Database(call, contest)
    for n in range(qsos):
        base.shack(f"{n:032x}", callsign=f"DL{n % 10}TST")
    return base


SERVER = Server(sa_home=database("PA0TST", 214), sa_portable=database("PA0TST/P", 37), sa_field_day=database("PA0TST/P", 88, True))
CLUB = Server(sa_club=database("PI0TST", 466))


def connect(login: dict, name: str):
    return (CLUB if login["host"].startswith("club") else SERVER)(login, name)


class Ft8Audio(SimulatedAudio):
    """A band full of FT8, for the waterfall."""

    def __init__(self) -> None:
        super().__init__()
        self._stations = ft8.Sound(16_000)

    def next_chunk(self) -> bytes:
        return b"".join(v.to_bytes(2, "little", signed=True) + b"\0\0" for v in self._stations.samples(160))


def example_ft8(workdir: Path) -> None:
    """The decoder and encoder of FT8, and a logbook, for a server started with a model."""
    folder = workdir / "ft8"
    (folder / "usr/bin").mkdir(parents=True)
    (folder / "usr/bin/jt9").touch()
    (folder / "cty.dat").write_text(ft8.COUNTRIES)
    Digi.__init__.__defaults__ = (folder, *Digi.__init__.__defaults__[1:])
    program = [sys.executable, str(Path(ft8.__file__))]
    Digi.decoder = lambda self, options, at, path: [*program, "jt9", str(workdir), *options]
    Digi.encoder = lambda self, name, text: [*program, "code", str(workdir), text]


def example_logbook(app: WebApp) -> None:
    app.servers._connect = connect
    app.servers.save("", "Shack NAS", "192.168.1.20", 3306, "logbook", "right")
    app.servers.save("", "Club", "club.example", 3306, "pa0tst", "right")
    app.logbook.create(STATION)
    app.logbook.load("".join(map(adif, QSOS)))


async def example_switch(app: WebApp) -> None:
    """An Antenna Meister, for the plugins."""
    switch = FakeMeister()
    switch.names = dict(enumerate(("160m", "Dipole_80/40", "Beam", "Vertical", "Loop", "6m_Yagi", "-", "Dummy_load"), 1))
    switch.tx = switch.rx = {1: 1 << 1, 2: 1 << 2 | 1 << 4, 3: 1 << 6 | 1 << 8, 4: 1 << 4 | 1 << 6, 5: 1 << 2}
    switch.bands[6][0] = "20m"
    switch.selected = {1: 3, 2: 2}
    await switch.start()
    app.example_switch = switch
    await app.plugins.change("meister", {"on": True, "host": "127.0.0.1", "tcp": switch.port})


async def example_rotor(app: WebApp) -> None:
    """A rotator on a serial port that is not there."""
    app.example_rotor = rotor = FakeRotor(az=62, el=12, wide=True, speed=12, pause=0.8)
    usb = SimpleNamespace(device="/dev/ttyUSB2", vid=0x1A86, pid=0x7523, serial_number=None, location="1-1.3", description="USB Serial", interface=None, product=None)
    usb2 = SimpleNamespace(device="/dev/ttyUSB3", vid=0x0403, pid=0x6001, serial_number="AQ1", location="1-1.4", description="USB Serial", interface=None, product=None)
    bcd._all = lambda: [usb, usb2]
    gs232._open = lambda device, baud: rotor
    await app.rotator.change({"on": True, "port": bcd.ports("")[0]["id"], "range": 450, "antennas": [
        {"name": "Beam on the tower", "antenna": "beam", "ground": "average", "noise": "residential", "power": 100, "cable": 1, "height": 15, "gain": 5, "back": 20, "width": 50,
         "bands": ["20m", "17m", "15m", "12m", "10m"], "turns": True},
        {"name": "Dipole", "antenna": "dipole", "ground": "average", "noise": "residential", "toward": 90, "bands": ["80m", "40m"], "turns": False}]})
    dashboard.fetch = lambda url, body, headers: (200, "", '{"success": true}')  # nothing goes out
    await app.dashboard.change({"on": True, "feed": "portable", "api_key": "example"})
    app.example_amplifier = amplifier = FakeSpe("13K")
    amplifier.operate = amplifier.sending = True
    amplifier.watts = 780
    spe._open = lambda device, baud: amplifier
    await app.amplifier.change({"on": True, "port": bcd.ports("")[1]["id"]})


class ExampleScope(SimulatedScope):
    """The simulated picture with what a radio's frame tells besides: the range (20 kHz CENTER around
    the filter, USB) and an audio spectrum with a 1000 Hz tone, for each receiver."""

    VFO = (14_074_000, 7_074_000)  # the simulated radio's

    def __init__(self, model: str, **kw) -> None:
        super().__init__(**kw)
        self.layouts = SCOPE_LAYOUTS[model]

    def next_frame(self) -> bytes:
        frame = bytearray(super().next_frame())
        rng = self._rng
        for layout, vfo in zip(self.layouts, self.VFO):
            if layout.row:  # SUB: the same signals the other way round
                frame[layout.row : layout.row + 850] = bytes(reversed(frame[:850]))
            middle = vfo + 1_500  # USB, no IF shift; CENTER draws around the filter
            frame[layout.span] = 0x04  # 20 kHz, CENTER
            for at, hz in ((layout.filter, middle), (layout.centre, middle), (layout.left, middle - 10_000)):
                frame[at : at + 4] = hz.to_bytes(4, "big")
            if layout.vfo_bcd:
                frame[layout.vfo : layout.vfo + 5] = bytes.fromhex(f"{vfo:010d}")
            else:
                frame[layout.vfo : layout.vfo + 4] = vfo.to_bytes(4, "big")
            # Inverted like the row: 0 is the strongest.
            af = [255] + [max(0, min(255, 140 + rng.randint(-12, 12) - (60 if 15 <= i <= 120 else 0))) for i in range(1, 200)]
            af[47:52] = [30, 12, 5, 12, 30]
            frame[layout.af : layout.af + 200] = bytes(af)
        return bytes(frame)


def build(cfg):
    # What a Pi logs; the radio, audio and scope are simulated all the same.
    log.info("RX audio: %s, TX audio: %s, scope: %s", cfg.audio.source, cfg.audio.tx, cfg.scope.source)
    return ScuLanServer(cfg.server, SimulatedRadio(cfg.radio.model), audio=Ft8Audio(), tx_audio=WavFileSink(Path(sys.argv[1]) / "tx.wav"),
                        scope=ExampleScope(cfg.radio.model, fps=cfg.scope.max_fps))


web_app.addresses = lambda: [{"type": n["type"], "address": n["address"]} for n in NETWORK["devices"] if n.get("address")]


class ExampleApp(WebApp):
    ROUTES = WebApp.ROUTES | {("POST", "/api/example/confirm"): ("example_confirm", True)}
    confirm = 0

    async def _start_https(self, web):
        # The pictures are made over HTTP; the status page shows a certificate as on a Pi.
        self.fingerprint = ":".join(f"{(i * 37 + 11) % 256:02X}" for i in range(32))
        return None

    async def devices(self, request):
        return Response.json({
            "cat": {"ok": True, "text": FOUND["port"]},
            "audio": {"ok": True, "text": "plughw:CARD=CODEC,DEV=0"},
            "board": detect.pi_model(),
            "board_method": detect.PIO,
            "scope": {"ok": True, "text": "This Pi can read the scope.", "method": detect.PIO},
            "wiring": detect.scope_wiring(),
        })

    async def get_settings(self, request):
        return Response.json(settings.current(self.data) | {"has_bluetooth": True, "bluetooth": True})

    async def get_network(self, request):
        return Response.json(NETWORK | {"confirm": self.confirm})

    async def network_confirm(self, request):
        return Response.json({"confirm": self.confirm})

    async def wifi_scan(self, request):
        return Response.json({"networks": SCAN})

    async def get_ssh(self, request):
        return Response.json(ssh.state(active=lambda: False, has_user=lambda: True))

    async def get_bluetooth(self, request):
        return Response.json(BLUETOOTH)

    async def check_update(self, request):
        return Response.json(UPDATE)

    async def example_confirm(self, request):
        self.confirm = int(request.json().get("seconds", 0))
        return Response.json({})


async def main(workdir: Path, model: str = "", plugins: str = "") -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    path = workdir / "piscu-lan.toml"
    account = '\n[radio]\nmodel = "%s"\n\n[[account]]\nusername = "%s"\npassword = "%s"\n\n[audio]\ntx = "alsa"\n' % (model, *ACCOUNT)
    path.write_text(CONFIG + (account if model else ""))
    if model:
        example_ft8(workdir)
    app = ExampleApp(path, build, probe=lambda: FOUND)
    web_app.temperatures = lambda: {"temperatures": [("Processor", 57.3), ("I/O chip (RP1)", 49.8)], "own_fan": None}
    app.panel = SimpleNamespace(status=lambda: {"leds": None, "fan": "pwm", "fan_speed": 0.41, "temperature": 57.3, "rpm": 2310, "fan_start": 55.0})
    await app.start()
    if model:
        example_logbook(app)
    if plugins:
        app.voacap = Voacap(build_voacap(ROOT / "native" / "piscu-voacap.c", workdir / "piscu-voacap.exe"), DATA)
        await example_switch(app)
        await example_rotor(app)
    try:
        await asyncio.Event().wait()
    finally:
        await app.stop()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), *sys.argv[2:4]))
