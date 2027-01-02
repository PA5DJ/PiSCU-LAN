"""The Pi's own network: cable and Wi-Fi, DHCP or a fixed address.

Uses NetworkManager (standard since Raspberry Pi OS 12) through ``nmcli``. A
polkit rule from the installer allows that without root rights.

A change that can cut off the browser is made under a NetworkManager
checkpoint: unless it is confirmed in time, NetworkManager itself puts the old
settings back, even if this program is gone.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import shutil
import socket
import struct
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

#: Seconds to confirm a change before it is undone.
CONFIRM_TIME = 180
COUNTRIES = Path("/usr/share/zoneinfo/iso3166.tab")
INTERFACES = Path("/sys/class/net")
#: Linux ioctl: the IPv4 address of an interface (netdevice(7)).
SIOCGIFADDR = 0x8915
REGDOM = Path("/sys/module/cfg80211/parameters/ieee80211_regdom")
CMDLINE = Path("/boot/firmware/cmdline.txt")
#: systemd (piscu-lan-country.path) sets the Wi-Fi country when this file appears.
COUNTRY_REQUEST = Path("/run/piscu-lan/wifi-country")
#: The name of the connection for the Pi's own Wi-Fi network (hotspot.py). Those of saved networks have a space.
HOTSPOT = "PiSCU-LAN-hotspot"
TYPES = {"802-3-ethernet": "ethernet", "802-11-wireless": "wifi"}
NM = ("org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager", "org.freedesktop.NetworkManager")


class NetworkError(ValueError):
    """A wrong setting, or NetworkManager refused it."""


def _address(name: str) -> str:
    """The IPv4 address of an interface, empty without one."""
    try:
        import fcntl  # not on Windows

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            answer = fcntl.ioctl(sock.fileno(), SIOCGIFADDR, struct.pack("256s", name.encode()[:15]))
    except (ImportError, OSError):
        return ""
    return socket.inet_ntoa(answer[20:24])


def addresses(ask: Callable[[str], str] = _address) -> list[dict]:
    """The IPv4 addresses of this Pi: the cable first, then Wi-Fi. Quick enough to ask for every few seconds."""
    found = []
    for path in sorted(INTERFACES.glob("*")):
        if (path / "device").exists() and (address := ask(path.name)):  # not the loopback, a bridge or a tunnel
            found.append({"type": "wifi" if (path / "wireless").exists() else "ethernet", "address": address})
    return sorted(found, key=lambda a: a["type"] == "wifi")


def run_command(*args: str, timeout: float = 60.0) -> str:
    try:
        done = subprocess.run(
            args, capture_output=True, text=True, errors="replace", timeout=timeout, env={**os.environ, "LC_ALL": "C.UTF-8"}
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        # Not the exception's own text: it holds the arguments, so the password.
        raise NetworkError(f"{args[0]}: {type(exc).__name__}") from None
    if done.returncode:
        raise NetworkError((done.stderr or done.stdout).strip().removeprefix("Error: ") or f"{args[0]} failed")
    return done.stdout


def split_terse(line: str) -> list[str]:
    """Fields of ``nmcli -t``: separated by ``:``, with ``\\`` before a ``:`` or ``\\`` inside one."""
    return [re.sub(r"\\(.)", r"\1", f) for f in re.findall(r"(?:^|:)((?:\\.|[^:\\])*)", line)]


def netmask(prefix: str) -> str:
    return str(ipaddress.IPv4Network(f"0.0.0.0/{prefix}").netmask) if prefix else "255.255.255.0"


def ip_settings(form: dict) -> list[str]:
    """nmcli properties for DHCP, or for a fixed address. Raises NetworkError."""
    if form.get("method") == "auto":
        values = ("auto", "", "", "")
    elif form.get("method") == "manual":
        try:
            address = ipaddress.IPv4Interface(f"{str(form.get('address', '')).strip()}/{str(form.get('netmask', '')).strip()}")
        except ValueError:
            raise NetworkError("the IP address or netmask is not valid") from None
        net = address.network
        if not 8 <= net.prefixlen <= 30:
            raise NetworkError("the netmask is not valid")
        if address.ip in (net.network_address, net.broadcast_address) or address.ip.is_loopback or address.ip.is_multicast:
            raise NetworkError(f"{address.ip} cannot be used as an address in {net}")
        gateway = str(form.get("gateway", "")).strip()
        dns = str(form.get("dns", "")).replace(",", " ").split()
        try:
            servers = [str(ipaddress.IPv4Address(d)) for d in dns]
            if gateway and (ipaddress.IPv4Address(gateway) not in net or gateway == str(address.ip)):
                raise NetworkError(f"the gateway must be another address in {net}")
        except ipaddress.AddressValueError:
            raise NetworkError("the gateway or DNS address is not valid") from None
        values = ("manual", str(address), gateway, " ".join(servers))
    else:
        raise NetworkError("choose DHCP or a fixed address")
    names = ("ipv4.method", "ipv4.addresses", "ipv4.gateway", "ipv4.dns")
    return [x for pair in zip(names, values) for x in pair]


def check_ssid(ssid: object) -> str:
    if not isinstance(ssid, str) or not 1 <= len(ssid.encode()) <= 32 or not ssid.isprintable():
        raise NetworkError("the Wi-Fi name must be 1 to 32 characters")
    return ssid


def wifi_security(form: dict) -> list[str]:
    """nmcli properties for the Wi-Fi password. ``security`` is what the scan showed, or empty."""
    security, password = str(form.get("security", "")), form.get("password") or ""
    if "802.1X" in security:
        raise NetworkError("Wi-Fi networks with a username (802.1X) are not supported")
    if not password:
        if security:
            raise NetworkError("this network needs a password")
        return []
    if not isinstance(password, str) or not re.fullmatch(r"[ -~]{8,63}|[0-9a-fA-F]{64}", password):
        raise NetworkError("a Wi-Fi password has 8 to 63 characters, without accents")
    only_wpa3 = "WPA3" in security and "WPA2" not in security and "WPA1" not in security
    return ["wifi-sec.key-mgmt", "sae" if only_wpa3 else "wpa-psk", "wifi-sec.psk", password]


def check_wifi(form: dict) -> tuple[str, list[str]]:
    """The name and the nmcli properties of a network to add. Raises NetworkError."""
    return check_ssid(form.get("ssid")), [*wifi_security(form), *ip_settings(form)]


class Network:
    """Blocking; the web interface calls it in a thread."""

    def __init__(self, run: Callable[..., str] = run_command, clock: Callable[[], float] = time.monotonic) -> None:
        self.run = run
        self.clock = clock
        self._checkpoint = ""
        self._until = 0.0

    @staticmethod
    def available() -> bool:
        return shutil.which("nmcli") is not None

    def _table(self, fields: str, *args: str) -> list[list[str]]:
        return [split_terse(line) for line in self.run("nmcli", "-t", "-f", fields, *args).splitlines() if line]

    def _values(self, fields: str, *args: str) -> dict[str, str]:
        """One ``name:value`` per line, the value as it is."""
        lines = self.run("nmcli", "-t", "-e", "no", "-f", fields, *args).splitlines()
        values: dict[str, str] = {}
        for line in lines:
            name, _, value = line.partition(":")
            values.setdefault(name.split("[")[0], value)  # the first of several addresses
        return values

    # --------------------------------------------------------------- reading

    def profiles(self) -> list[dict]:
        """The saved connections for cable and Wi-Fi, in order of preference."""
        found = []
        fields = "UUID,TYPE,AUTOCONNECT-PRIORITY,DEVICE"
        for uuid, kind, priority, device in self._table(fields, "connection", "show"):
            if kind not in TYPES:
                continue
            wanted = "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,connection.interface-name"
            if TYPES[kind] == "wifi":
                wanted += ",802-11-wireless.ssid,802-11-wireless.mode"
            values = self._values(wanted, "connection", "show", "uuid", uuid)
            if values.get("802-11-wireless.mode") == "ap":
                continue
            address, _, prefix = values.get("ipv4.addresses", "").split(",")[0].partition("/")
            found.append(
                {
                    "uuid": uuid,
                    "type": TYPES[kind],
                    "priority": int(priority or 0),
                    "device": device,
                    "interface": values.get("connection.interface-name", ""),
                    "ssid": values.get("802-11-wireless.ssid", ""),
                    "method": "manual" if values.get("ipv4.method") == "manual" else "auto",
                    "address": address,
                    "netmask": netmask(prefix),
                    "gateway": values.get("ipv4.gateway", ""),
                    "dns": values.get("ipv4.dns", "").replace(",", " "),
                }
            )
        return sorted(found, key=lambda p: -p["priority"])

    def devices(self) -> list[dict]:
        found = []
        for name, kind, state, connection in self._table("DEVICE,TYPE,STATE,CONNECTION", "device", "status"):
            if kind not in ("ethernet", "wifi"):
                continue
            values = self._values("IP4.ADDRESS,IP4.GATEWAY", "device", "show", name)
            address, _, prefix = values.get("IP4.ADDRESS", "").partition("/")
            found.append(
                {
                    "name": name,
                    "type": kind,
                    "state": state,
                    "hotspot": connection == HOTSPOT,
                    "address": address,
                    "netmask": netmask(prefix),
                    "gateway": values.get("IP4.GATEWAY", ""),
                }
            )
        return found

    def overview(self) -> dict:
        if not self.available():
            return {"available": False}
        profiles = self.profiles()
        wired = next((p for p in sorted(profiles, key=lambda p: not p["device"]) if p["type"] == "ethernet"), None)
        return {
            "available": True,
            "devices": self.devices(),
            "wired": wired or {"uuid": "", "method": "auto", "netmask": "255.255.255.0"},
            "wifi": [p for p in profiles if p["type"] == "wifi"],
            "country": self.country(),
            "confirm": self.confirm_seconds(),
        }

    def exists(self, name: str) -> bool:
        return [name] in self._table("NAME", "connection", "show")

    def has_wifi(self) -> bool:
        """Whether there are saved Wi-Fi networks, apart from the Pi's own."""
        rows = self._table("NAME,TYPE", "connection", "show")
        return any(TYPES.get(kind) == "wifi" and name != HOTSPOT for name, kind in rows)

    def scan(self) -> list[dict]:
        """The networks in range, the strongest first, each name once."""
        best: dict[str, dict] = {}
        for ssid, signal, security in self._table("SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes"):
            if ssid and int(signal or 0) > best.get(ssid, {"signal": -1})["signal"]:
                best[ssid] = {"ssid": ssid, "signal": int(signal or 0), "security": security.replace("--", "")}
        return sorted(best.values(), key=lambda n: -n["signal"])

    # --------------------------------------------------------------- country

    @staticmethod
    def country() -> str:
        # The kernel's value only follows after a restart, its command line at once.
        for path, pattern in ((CMDLINE, r"ieee80211_regdom=([A-Z]{2})\b"), (REGDOM, r"^([A-Z]{2})$")):
            try:
                if found := re.search(pattern, path.read_text().strip()):
                    return found[1]
            except OSError:
                pass
        return ""

    @staticmethod
    def countries() -> list[list[str]]:
        try:
            lines = COUNTRIES.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return sorted((line.split("\t")[:2] for line in lines if line and line[0] != "#"), key=lambda c: c[1])

    def set_country(self, code: object) -> None:
        """Until it is set, Raspberry Pi OS keeps Wi-Fi off. It needs root, so systemd does it."""
        if not isinstance(code, str) or code not in (c[0] for c in self.countries()):
            raise NetworkError("choose a country from the list")
        try:
            COUNTRY_REQUEST.write_text(code)
        except OSError as exc:
            raise NetworkError(f"cannot set the country: {exc.strerror}") from None

    # -------------------------------------------------------------- changing

    def confirm_seconds(self) -> int:
        """Seconds left to confirm the last change; 0 if there is nothing to confirm."""
        return max(0, round(self._until - self.clock())) if self._checkpoint else 0

    def undone(self) -> bool:
        """True once, when a change was not confirmed in time."""
        if not self._checkpoint or self.confirm_seconds():
            return False
        self._checkpoint = ""
        return True

    def _begin(self) -> None:
        if self.confirm_seconds():
            raise NetworkError("first confirm the previous change, or wait until it is undone")
        answer = self.run("busctl", "call", *NM, "CheckpointCreate", "aouu", "0", str(CONFIRM_TIME), "0")
        found = re.search(r'"(/[\w/]+)"', answer)
        if not found:
            raise NetworkError("NetworkManager cannot protect this change, so it was not made")
        self._checkpoint, self._until = found[1], self.clock() + CONFIRM_TIME

    def _end(self, method: str) -> None:
        checkpoint, self._checkpoint = self._checkpoint, ""
        if checkpoint:
            self.run("busctl", "call", *NM, method, "o", checkpoint)

    def keep(self) -> None:
        if not self.confirm_seconds():
            raise NetworkError("there is nothing to confirm: the old settings are back")
        self._end("CheckpointDestroy")

    def set_ip(self, uuid: str, form: dict) -> Callable[[], None]:
        """Checks and prepares a change. Call the result to make it, after answering the browser.

        An empty ``uuid`` means the cable, when it has no profile yet.
        """
        settings = ip_settings(form)
        profile = next((p for p in self.profiles() if p["uuid"] == uuid), None)
        if uuid and profile is None:
            raise NetworkError("this connection no longer exists")
        if profile is None:
            device = next((d["name"] for d in self.devices() if d["type"] == "ethernet"), None)
            if device is None:
                raise NetworkError("no network cable port found")
            return lambda: self._add("type", "ethernet", "con-name", "PiSCU-LAN cable", "ifname", device, *settings) and None
        if not profile["device"]:  # not in use: nothing can be cut off
            return lambda: self.run("nmcli", "connection", "modify", "uuid", uuid, *settings) and None
        self._begin()

        def apply() -> None:
            try:
                self.run("nmcli", "connection", "modify", "uuid", uuid, *settings)
                self.run("nmcli", "--wait", "45", "connection", "up", "uuid", uuid)
            except NetworkError as exc:
                log.warning("network change failed, going back: %s", exc)
                self._end("CheckpointRollback")

        return apply

    def _add(self, *args: str) -> str:
        answer = self.run("nmcli", "connection", "add", *args)
        found = re.search(r"\(([0-9a-f-]{36})\)", answer)
        if not found:
            raise NetworkError("NetworkManager did not add the connection")
        return found[1]

    def add_wifi(self, form: dict) -> None:
        """Saves a network; with ``connect`` also joins it, and forgets it again if that fails."""
        ssid, settings = check_wifi(form)
        if form.get("hidden") is True:
            settings += ["wifi.hidden", "yes"]
        old = [p for p in self.profiles() if p["type"] == "wifi"]
        same = [p["uuid"] for p in old if p["ssid"] == ssid]
        if form.get("connect") is True and self.confirm_seconds():
            raise NetworkError("first confirm the previous change, or wait until it is undone")
        # A new network goes to the end; one that replaces its old settings keeps its place.
        priority = next((p["priority"] for p in old if p["ssid"] == ssid), min([p["priority"] for p in old] + [1]) - 1)
        uuid = self._add(
            "type", "wifi", "ifname", "*", "con-name", f"PiSCU-LAN {ssid}", "ssid", ssid, "autoconnect", "no",
            "connection.autoconnect-priority", str(priority), *settings,
        )  # fmt: skip
        try:
            if form.get("connect") is True:
                self.run("nmcli", "--wait", "45", "connection", "up", "uuid", uuid)
            self.run("nmcli", "connection", "modify", "uuid", uuid, "connection.autoconnect", "yes")
        except NetworkError as exc:
            self.run("nmcli", "connection", "delete", "uuid", uuid)
            raise NetworkError(f"cannot connect to {ssid}: {exc}") from None
        for other in same:
            self.run("nmcli", "connection", "delete", "uuid", other)

    def _wifi_uuids(self) -> list[str]:
        return [p["uuid"] for p in self.profiles() if p["type"] == "wifi"]

    def order_wifi(self, uuids: object) -> None:
        """The first in the list is joined first when several are in range."""
        if not isinstance(uuids, list) or sorted(map(str, uuids)) != sorted(self._wifi_uuids()):
            raise NetworkError("the list of networks has changed, load the page again")
        for i, uuid in enumerate(uuids):
            self.run("nmcli", "connection", "modify", "uuid", uuid, "connection.autoconnect-priority", str(len(uuids) - i))

    def forget_wifi(self, uuid: object) -> None:
        if uuid not in self._wifi_uuids():
            raise NetworkError("this network is no longer saved")
        self.run("nmcli", "connection", "delete", "uuid", str(uuid))
