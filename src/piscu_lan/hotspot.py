"""The Pi's own Wi-Fi network, for when there is no other way to reach it.

A Pi without a network cable (a Zero 2 W has no socket for one) cannot be set up in the browser until
it is on Wi-Fi, and Wi-Fi is set up in the browser. So when the Pi has had no network for a while, it
makes one: join it, open http://10.42.0.1 and choose a network. It goes away as soon as the Pi has a
network again.

* The SD card image is the same for everybody, so the standard password is no secret. A file on the
  card's boot partition can give another one.
* Only the web interface can be reached through it: deploy/piscu-lan-hotspot.sh, a NetworkManager
  dispatcher script, blocks the rest.
* A new Pi whose time for the setup is over makes no hotspot.
* The Pi has one Wi-Fi radio, so while the hotspot is up it cannot join a saved network. With saved
  networks and nobody on the hotspot, it is taken down now and then to try them.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from .network import HOTSPOT, Network, NetworkError, check_wifi, wifi_security

log = logging.getLogger(__name__)

ADDRESS = "10.42.0.1"
PASSWORD = "pisculan"
#: On the SD card's boot partition, which any computer can read: another password.
PASSWORD_FILE = Path("/boot/firmware/piscu-lan-hotspot.txt")
SERIAL = Path("/sys/firmware/devicetree/base/serial-number")
#: systemd (piscu-lan-hotspot.path) switches the Wi-Fi radio on when this file appears.
RADIO_REQUEST = Path("/run/piscu-lan/hotspot")

#: Seconds between two looks at the network.
INTERVAL = 15.0
#: Seconds without a network before the hotspot comes: without saved Wi-Fi networks, and with.
WAIT_NEW = 60.0
WAIT_SAVED = 180.0
#: With saved networks and nobody on the hotspot: seconds it stays up, then seconds to try them.
HOLD = 180.0
RETRY = 45.0


def name() -> str:
    """Different for each Pi, so two of them can be told apart."""
    try:
        serial = SERIAL.read_text().strip("\0\n ")
    except OSError:
        serial = ""
    return f"PiSCU-LAN-{serial[-4:]}" if len(serial) >= 4 and serial.isalnum() else "PiSCU-LAN"


def password() -> str:
    """Raises NetworkError if the file is there but cannot be used: whoever made it wants no known password."""
    try:
        text = PASSWORD_FILE.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return PASSWORD
    except (OSError, ValueError) as exc:
        raise NetworkError(f"{PASSWORD_FILE.name} cannot be read: {type(exc).__name__}") from None
    own = text.strip()
    try:
        wifi_security({"security": "WPA2", "password": own})
    except NetworkError as exc:
        raise NetworkError(f"{PASSWORD_FILE.name}: {exc}") from None
    return own


class Hotspot:
    """Blocking; the web interface calls it in a thread, one call at a time."""

    def __init__(
        self,
        network: Network,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.network = network
        self.clock = clock
        self.sleep = sleep
        self.active = False
        self.ssid = name()
        #: Why the last network chosen through the hotspot could not be joined.
        self.error = ""
        #: The networks in range, from before the hotspot: with it, the Pi may not be able to search.
        self.seen: list[dict] = []
        self._offline_since: float | None = None
        self._up_since = 0.0
        self._wait: float | None = None  # instead of the usual wait

    def tick(self, allowed: bool) -> None:
        """Makes or removes the hotspot, if it is time for that."""
        if not self.network.available() or self.network.confirm_seconds():
            return
        now = self.clock()
        devices = self.network.devices()
        self.active = any(d["hotspot"] for d in devices)
        online = any(
            not d["hotspot"]
            and (d["state"].startswith("connected") or (d["address"] and not d["address"].startswith("169.254.")))
            for d in devices
        )
        radio = next((d for d in devices if d["type"] == "wifi" and d["state"] != "unmanaged"), None)
        if self.active:
            if online or not allowed:
                self.stop("there is a network again" if online else "it is not allowed now")
            elif now - self._up_since >= HOLD and self.network.has_wifi() and not self._in_use(radio):
                self.stop("trying the saved networks")
                self._wait = RETRY
            return
        if online or not allowed or radio is None:
            self._offline_since = self._wait = None
            return
        if self._offline_since is None:
            self._offline_since = now
        wait = self._wait
        if wait is None:
            wait = WAIT_SAVED if self.network.has_wifi() else WAIT_NEW
        if now - self._offline_since >= wait:
            self._offline_since = now  # if it fails, wait again
            self.start(radio["name"])

    def start(self, device: str) -> None:
        own = password()
        self._radio_on(device)
        self._search()
        self._remove()
        self.network.run(
            "nmcli", "connection", "add", "save", "no", "type", "wifi", "ifname", device, "con-name", HOTSPOT,
            "autoconnect", "no", "ssid", self.ssid,
            # Channel 6 in the 2.4 GHz band is allowed everywhere, also before the country is set.
            "wifi.mode", "ap", "wifi.band", "bg", "wifi.channel", "6",
            "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.proto", "rsn", "wifi-sec.pairwise", "ccmp",
            "wifi-sec.group", "ccmp", "wifi-sec.pmf", "disable", "wifi-sec.psk", own,
            "ipv4.method", "shared", "ipv4.addresses", f"{ADDRESS}/24", "ipv6.method", "disabled",
        )  # fmt: skip
        try:
            self.network.run("nmcli", "--wait", "30", "connection", "up", "id", HOTSPOT)
        except NetworkError:
            self._remove()
            raise
        self.active = True
        self._up_since = self.clock()
        self._offline_since = self._wait = None
        log.warning("no network: made the Wi-Fi hotspot %s, open http://%s", self.ssid, ADDRESS)

    def stop(self, why: str) -> None:
        self._remove()
        self.active = False
        log.info("Wi-Fi hotspot removed: %s", why)

    def join(self, form: dict) -> None:
        """Changes the hotspot for the network in ``form``. If that fails, the hotspot comes back, with the reason."""
        device = next((d["name"] for d in self.network.devices() if d["hotspot"]), None)
        self.error = ""
        self.stop(f"joining {form.get('ssid')}")
        try:
            # NetworkManager only joins what it has seen, and it saw nothing while it was a hotspot.
            self._search(None if form.get("hidden") is True else form.get("ssid"))
            self.network.add_wifi(form)
        except NetworkError as exc:
            self.error = str(exc)
            log.warning("%s", exc)
            if device is not None:
                self.start(device)

    def check(self, form: dict) -> None:
        """What can be known to be wrong before the hotspot goes away. Raises NetworkError."""
        check_wifi(form)
        if not self.network.country():
            raise NetworkError("choose the Wi-Fi country first")

    def _remove(self) -> None:
        """The hotspot's connection, also one that an earlier run of this program left."""
        if self.network.exists(HOTSPOT):
            self.network.run("nmcli", "connection", "delete", "id", HOTSPOT)

    def _radio_on(self, device: str) -> None:
        """Raspberry Pi OS keeps Wi-Fi off until the country is set. It needs root, so systemd does it."""

        def off() -> bool:
            return any(d["name"] == device and d["state"] == "unavailable" for d in self.network.devices())

        if not off():
            return
        try:
            RADIO_REQUEST.touch()
        except OSError as exc:
            raise NetworkError(f"cannot switch Wi-Fi on: {exc.strerror}") from None
        for _ in range(10):
            self.sleep(1.5)
            if not off():
                return
        raise NetworkError("Wi-Fi does not switch on")

    def _search(self, ssid: object = None) -> None:
        """Looks for networks, until there are any, or ``ssid`` is among them. None is no reason to stop."""
        for attempt in range(4):
            if attempt:
                self.sleep(3.0)
            try:
                found = self.network.scan()
            except NetworkError:  # it searched a moment ago, or is still starting
                continue
            if found:
                self.seen = found
            if found if ssid is None else any(n["ssid"] == ssid for n in found):
                return

    def _in_use(self, radio: dict | None) -> bool:
        if radio is None:
            return False
        try:
            return "Station " in self.network.run("iw", "dev", radio["name"], "station", "dump")
        except NetworkError:
            return True  # unknown: leave it
