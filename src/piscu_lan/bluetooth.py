"""A Bluetooth serial port (SPP), through BlueZ on D-Bus.

BlueZ handles the radio link and the pairing. It hands over each connection
as a socket, which goes to ``on_connect``.

Who may connect: a device that was paired and then trusted, and only this
program makes it trusted, after a "yes" in the web interface. Outside the few
minutes that pairing is open, the Pi is invisible and every request is refused.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from .within import within

log = logging.getLogger(__name__)

SPP_UUID = "00001101-0000-1000-8000-00805f9b34fb"
BLUEZ = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
PROPERTIES = "org.freedesktop.DBus.Properties"
DBUS = "org.freedesktop.DBus"
PROFILE_PATH = "/piscu/serial"
AGENT_PATH = "/piscu/agent"
#: Seconds that a new device can pair.
PAIR_TIME = 180
#: Seconds between checks of the adapter, also after an error.
CHECK_INTERVAL = 10.0

#: Raspberry Pi OS blocks Bluetooth and Wi-Fi with rfkill until the Wi-Fi country is set, but
#: Bluetooth does not need a country. It needs root to unblock it, so systemd does that
#: (piscu-lan-bluetooth.path) when this file appears.
RFKILL = Path("/sys/class/rfkill")
UNBLOCK_REQUEST = Path("/run/piscu-lan/bluetooth-unblock")

OnConnect = Callable[[str, asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


class BluetoothError(Exception):
    pass


def blocked(folder: Path = RFKILL) -> bool:
    """Whether Linux has Bluetooth switched off with rfkill (soft, so it can be switched on)."""
    for device in folder.glob("rfkill*"):
        try:
            if (device / "type").read_text().strip() == "bluetooth" and (device / "soft").read_text().strip() == "1":
                return True
        except OSError:
            continue
    return False


async def system_bus():
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus

    return await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()


class BluetoothSerial:
    def __init__(
        self,
        connect=system_bus,
        clock: Callable[[], float] = time.monotonic,
        rfkill: Path = RFKILL,
        unblock: Path = UNBLOCK_REQUEST,
    ) -> None:
        self._connect = connect
        self._rfkill = rfkill
        self._unblock = unblock
        self._clock = clock
        self._bus = None
        self._owner = ""  # the running BlueZ that knows us
        self._adapter = ""
        self._objects: dict[str, dict] = {}
        self._problem = "starting"
        self._lock = asyncio.Lock()
        self._until = 0.0  # pairing is open
        self._question: tuple[object, str, str] | None = None  # message to answer, device, code
        self._on_connect: OnConnect | None = None
        self._watcher: asyncio.Task | None = None
        self._links: dict[asyncio.Task, str] = {}  # running connections, per device

    async def start(self, on_connect: OnConnect) -> None:
        self._on_connect = on_connect
        self._watcher = asyncio.create_task(self._watch(), name="bluetooth")

    async def stop(self) -> None:
        if self._watcher is not None:
            self._watcher.cancel()
            await asyncio.gather(self._watcher, return_exceptions=True)
        tasks = list(self._links)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._until > self._clock():
            try:
                await self._visible(False)
            except BluetoothError:
                pass
        self._drop_bus()

    def connected(self) -> bool:
        """A device is connected to the serial port now."""
        return bool(self._links)

    # ---------------------------------------------------------- web interface

    async def status(self) -> dict:
        await self._check()
        left = max(0, round(self._until - self._clock()))
        _, device, code = self._question or (None, "", "")
        own = self._objects.get(self._adapter, {}).get(ADAPTER, {})
        return {
            "problem": self._problem,
            "name": own.get("Alias", ""),
            "pairing": left,
            "question": {"name": self._name(device), "code": code} if device else None,
            "devices": [
                {
                    "address": d.get("Address", ""),
                    "name": self._name(path),
                    "connected": path in self._links.values(),
                }
                for path, d in self._devices()
                if d.get("Paired") and d.get("Trusted")
            ],
        }

    async def pair(self, on: bool) -> None:
        """Opens or closes the few minutes in which a new device can pair."""
        await self._check()
        if self._problem:
            raise BluetoothError(self._problem)
        await self._visible(on)
        self._until = self._clock() + PAIR_TIME if on else 0.0
        if not on:
            await self.answer(False)
        log.info("Bluetooth: pairing is %s", f"open for {PAIR_TIME} s" if on else "closed")

    async def answer(self, yes: bool) -> None:
        """Answers the pairing request that ``status`` shows as "question"."""
        if self._question is None:
            if yes:
                raise BluetoothError("the device does not ask to pair any more")
            return
        (msg, device, _), self._question = self._question, None
        if yes:
            try:
                await self._set(device, DEVICE, "Trusted", "b", True)
            except BluetoothError:
                self._reply(msg, False)
                raise
        self._reply(msg, yes)
        log.info("Bluetooth: pairing with %s %s", self._name(device), "accepted" if yes else "refused")

    async def forget(self, address: str) -> None:
        await self._check()
        for path, d in self._devices():
            if d.get("Address") == address:
                await self._call(self._adapter, ADAPTER, "RemoveDevice", "o", [path])
                self._end_links(path)
                log.info("Bluetooth: %s removed", self._name(path))
                return
        raise BluetoothError("this device is not known")

    # ------------------------------------------------------------------ BlueZ

    async def _watch(self) -> None:
        while True:
            await self._check()
            await asyncio.sleep(CHECK_INTERVAL)

    async def _check(self) -> None:
        """Connects to BlueZ if needed, also after it was restarted, and looks at what it has."""
        async with self._lock:
            before = self._problem
            try:
                if self._bus is None or not self._bus.connected:
                    self._owner = ""
                    self._bus = await self._connect()
                    self._bus.add_message_handler(self._on_message)
                await self._set_up()
                self._problem = ""
            except BluetoothError as exc:
                self._problem = str(exc)
            except Exception as exc:  # noqa: BLE001  (no D-Bus, library missing, ...)
                self._problem = f"Bluetooth cannot be used: {exc}"
                self._drop_bus()
            if self._problem and self._problem != before:
                log.warning("Bluetooth: %s", self._problem)
            elif before and not self._problem:
                log.info("Bluetooth serial port ready")

    async def _set_up(self) -> None:
        from dbus_fast import Variant

        try:
            [owner] = await self._call("/org/freedesktop/DBus", DBUS, "GetNameOwner", "s", [BLUEZ], to=DBUS)
        except BluetoothError:
            self._owner = ""
            raise BluetoothError("the Bluetooth service of the Pi is not running") from None
        [objects] = await self._call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
        self._objects = {
            path: {name: {k: v.value for k, v in props.items()} for name, props in interfaces.items()}
            for path, interfaces in objects.items()
        }
        self._adapter = next((p for p, i in sorted(self._objects.items()) if ADAPTER in i), "")
        if not self._adapter:
            raise BluetoothError("no Bluetooth found on this Pi")
        if not self._objects[self._adapter][ADAPTER].get("Powered"):
            if blocked(self._rfkill):
                try:
                    self._unblock.write_text("bluetooth")
                except OSError as exc:
                    raise BluetoothError(f"Bluetooth is blocked (rfkill) and cannot be unblocked: {exc.strerror}") from None
                raise BluetoothError("Bluetooth is blocked (rfkill), switching it on")
            try:
                await self._set(self._adapter, ADAPTER, "Powered", "b", True)
            except BluetoothError as exc:
                raise BluetoothError(f"Bluetooth cannot be switched on ({exc})") from None
        if owner == self._owner:
            return
        await self._visible(False)  # a crash may have left it open
        options = {
            "Name": Variant("s", "PiSCU-LAN CAT"),
            "Role": Variant("s", "server"),
            "RequireAuthentication": Variant("b", True),
            "RequireAuthorization": Variant("b", False),  # _accept does that
        }
        manager = "/org/bluez"
        await self._call(
            manager, "org.bluez.ProfileManager1", "RegisterProfile", "osa{sv}", [PROFILE_PATH, SPP_UUID, options]
        )
        agents = "org.bluez.AgentManager1"
        await self._call(manager, agents, "RegisterAgent", "os", [AGENT_PATH, "DisplayYesNo"])
        await self._call(manager, agents, "RequestDefaultAgent", "o", [AGENT_PATH])
        self._owner = owner

    def _drop_bus(self) -> None:
        bus, self._bus, self._owner, self._question = self._bus, None, "", None
        if bus is not None:
            bus.disconnect()

    async def _call(self, path: str, interface: str, member: str, signature="", body=(), to=BLUEZ) -> list:
        from dbus_fast import Message, MessageType

        if self._bus is None:
            raise BluetoothError("Bluetooth is not ready")
        msg = Message(
            destination=to, path=path, interface=interface, member=member, signature=signature, body=list(body)
        )
        try:
            reply = await within(self._bus.call(msg), 10.0)
        except TimeoutError:
            raise BluetoothError(f"the Bluetooth service does not answer ({member})") from None
        if reply.message_type is MessageType.ERROR:
            raise BluetoothError(str(reply.body[0]) if reply.body else str(reply.error_name))
        return reply.body

    async def _set(self, path: str, interface: str, name: str, signature: str, value: object) -> None:
        from dbus_fast import Variant

        await self._call(path, PROPERTIES, "Set", "ssv", [interface, name, Variant(signature, value)])

    async def _visible(self, on: bool) -> None:
        if on:  # BlueZ itself closes it in time, also if this program is gone
            for name in ("DiscoverableTimeout", "PairableTimeout"):
                await self._set(self._adapter, ADAPTER, name, "u", PAIR_TIME)
        for name in ("Pairable", "Discoverable"):
            await self._set(self._adapter, ADAPTER, name, "b", on)

    def _devices(self) -> list[tuple[str, dict]]:
        return [(path, i[DEVICE]) for path, i in sorted(self._objects.items()) if DEVICE in i]

    def _name(self, path: str) -> str:
        d = self._objects.get(path, {}).get(DEVICE, {})
        return d.get("Alias") or d.get("Address") or path.rpartition("/dev_")[2].replace("_", ":")

    # -------------------------------------------------------- calls from BlueZ

    def _on_message(self, msg) -> object:
        from dbus_fast import Message, MessageType

        if msg.message_type is not MessageType.METHOD_CALL or msg.path not in (PROFILE_PATH, AGENT_PATH):
            return None
        call = (msg.path, msg.member)
        if msg.sender != self._owner and self._owner:
            return Message.new_error(msg, "org.bluez.Error.Rejected", "not BlueZ")
        if call == (PROFILE_PATH, "NewConnection"):
            # The socket is ours from here on.
            sock = self._socket(msg.unix_fds[msg.body[1]])
            task = asyncio.create_task(self._link(msg.body[0], sock))
            self._links[task] = msg.body[0]
            task.add_done_callback(lambda t: self._links.pop(t, None))
        elif call == (PROFILE_PATH, "RequestDisconnection"):
            self._end_links(msg.body[0])
        elif msg.member in ("RequestConfirmation", "RequestAuthorization"):
            return self._ask(msg)
        elif msg.member == "Cancel":
            self._question = None
        elif msg.member != "Release":  # PIN codes of very old devices, other services
            return Message.new_error(msg, "org.bluez.Error.Rejected", "not supported")
        return Message.new_method_return(msg)

    @staticmethod
    def _socket(fd: int) -> socket.socket:
        # Python may not know Bluetooth sockets. With the family given it does not need to.
        return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM, 0, fd)

    def _ask(self, msg) -> object:
        from dbus_fast import Message

        if self._clock() >= self._until:
            log.warning("Bluetooth: %s wants to pair: refused", self._name(msg.body[0]))
            return Message.new_error(msg, "org.bluez.Error.Rejected", "pairing is closed")
        if self._question is not None:
            self._reply(self._question[0], False)
        # Devices without a screen give no code to compare.
        code = f"{msg.body[1]:06d}" if msg.member == "RequestConfirmation" else ""
        self._question = (msg, msg.body[0], code)
        return True  # answered later, by the user

    def _reply(self, msg, yes: bool) -> None:
        from dbus_fast import Message

        if self._bus is not None:
            rejected = "org.bluez.Error.Rejected"
            self._bus.send(Message.new_method_return(msg) if yes else Message.new_error(msg, rejected, "refused"))

    # ------------------------------------------------------------- connections

    def _end_links(self, path: str) -> None:
        for task, device in self._links.items():
            if device == path:
                task.cancel()

    async def _link(self, path: str, sock: socket.socket) -> None:
        try:
            sock.setblocking(False)
            [props] = await self._call(path, PROPERTIES, "GetAll", "s", [DEVICE])
            name = props["Alias"].value if "Alias" in props else self._name(path)
            if not all(key in props and props[key].value for key in ("Paired", "Trusted")):
                log.warning("Bluetooth: %s refused: not paired here", name)
                return
            reader, writer = await asyncio.open_connection(sock=sock)
            try:
                assert self._on_connect is not None
                await self._on_connect(name, reader, writer)
            finally:
                # BlueZ has the socket open too, so closing it alone does not hang up.
                self._hang_up(sock)
                writer.transport.abort()
        except BluetoothError as exc:
            log.warning("Bluetooth: connection refused: %s", exc)
        finally:
            self._hang_up(sock)
            sock.close()

    @staticmethod
    def _hang_up(sock: socket.socket) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # already gone
