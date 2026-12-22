"""The web interface with a simulated radio and example data, for the screenshots in docs/images.

Runs on any computer: the parts that need a Raspberry Pi (the Pi model, the network, Bluetooth,
SSH, updates) answer with fixed example values. Started by shoot.py; by hand:

    .venv/bin/python tools/screenshots/serve.py WORKDIR [MODEL]

With a MODEL, such as FTDX101MP, it is already set up for that radio: no wizard, and a login of its own
(ACCOUNT below), for this example server only.
"""

import asyncio
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from piscu_lan import detect, settings, ssh
from piscu_lan.audio import SimulatedAudio
from piscu_lan.cat import SimulatedRadio
from piscu_lan.protocol.messages import SCOPE_LAYOUTS
from piscu_lan.scope import SimulatedScope
from piscu_lan.server.udp import ScuLanServer
from piscu_lan.web import app as web_app
from piscu_lan.web.app import WebApp
from piscu_lan.web.http import Response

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
    return ScuLanServer(cfg.server, SimulatedRadio(cfg.radio.model), audio=SimulatedAudio(),
                        scope=ExampleScope(cfg.radio.model, fps=cfg.scope.max_fps))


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


async def main(workdir: Path, model: str = "") -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    path = workdir / "piscu-lan.toml"
    account = '\n[radio]\nmodel = "%s"\n\n[[account]]\nusername = "%s"\npassword = "%s"\n' % (model, *ACCOUNT)
    path.write_text(CONFIG + (account if model else ""))
    app = ExampleApp(path, build, probe=lambda: FOUND)
    await app.start()
    try:
        await asyncio.Event().wait()
    finally:
        await app.stop()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), *sys.argv[2:3]))
