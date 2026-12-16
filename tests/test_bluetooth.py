"""The Bluetooth serial port: who may connect and pair, and sharing the radio with the network."""

import asyncio
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from dbus_fast import Message, MessageType, Variant
from piscu_lan import bluetooth
from piscu_lan.bluetooth import ADAPTER, AGENT_PATH, DEVICE, PROFILE_PATH, BluetoothError, BluetoothSerial
from piscu_lan.cat import SimulatedRadio
from piscu_lan.client import ScuLanClient
from piscu_lan.config import parse
from piscu_lan.server.ptt import PttConfig, PttGuard
from piscu_lan.server.udp import ScuLanServer

from test_web import ACCOUNT, free_udp_base, with_app

HCI = "/org/bluez/hci0"
LAPTOP = HCI + "/dev_AA_BB_CC_DD_EE_FF"
BLUEZ_ID = ":1.7"


class FakeBlueZ:
    """Answers like BlueZ, from a table of properties."""

    def __init__(self, paired=True, trusted=True):
        self.objects = {
            HCI: {ADAPTER: {"Powered": False, "Alias": "piscu-lan", "Pairable": True, "Discoverable": True}},
            LAPTOP: {DEVICE: {"Address": "AA:BB:CC:DD:EE:FF", "Alias": "Laptop", "Paired": paired, "Trusted": trusted}},
        }
        self.calls = []

    @property
    def adapter(self):
        return self.objects[HCI][ADAPTER]

    @property
    def laptop(self):
        return self.objects[LAPTOP][DEVICE]

    def answer(self, msg):
        def ok(signature="", *body):
            return Message.new_method_return(msg, signature, list(body))

        def wrap(props):
            return {k: Variant("b" if isinstance(v, bool) else "u" if isinstance(v, int) else "s", v) for k, v in props.items()}

        self.calls.append(msg.member)
        match msg.member:
            case "GetManagedObjects":
                return ok("a{oa{sa{sv}}}", {p: {i: wrap(v) for i, v in x.items()} for p, x in self.objects.items()})
            case "GetAll":
                return ok("a{sv}", wrap(self.objects[msg.path][msg.body[0]]))
            case "Set":
                self.objects[msg.path][msg.body[0]][msg.body[1]] = msg.body[2].value
            case "RemoveDevice":
                del self.objects[msg.body[0]]
            case "RegisterProfile":
                path, uuid, options = msg.body
                assert (path, uuid) == (PROFILE_PATH, bluetooth.SPP_UUID)
                assert options["RequireAuthentication"].value is True
            case "RegisterAgent":
                assert msg.body == [AGENT_PATH, "DisplayYesNo"]
        return ok()


class FakeBus:
    def __init__(self, bluez):
        self.bluez, self.connected, self.sent, self.owner = bluez, True, [], BLUEZ_ID

    def add_message_handler(self, handler):
        self.handler = handler

    async def call(self, msg):
        msg.serial = 1
        msg._marshall(False)  # fails if the arguments do not fit the signature
        if msg.member == "GetNameOwner":
            if not self.owner:
                return Message.new_error(msg, "org.freedesktop.DBus.Error.NameHasNoOwner", "no owner")
            return Message.new_method_return(msg, "s", [self.owner])
        return self.bluez.answer(msg)

    def send(self, msg):
        self.sent.append(msg)

    def disconnect(self):
        self.connected = False

    def from_bluez(self, path, member, signature, body, sender=BLUEZ_ID, fds=()):
        interface = "org.bluez.Profile1" if path == PROFILE_PATH else "org.bluez.Agent1"
        msg = Message(path=path, interface=interface, member=member, signature=signature, body=body, serial=5,
                      sender=sender, destination=":1.9", unix_fds=list(fds))
        return self.handler(msg)


def run(test, rfkill=Path("/no/rfkill"), unblock=Path("/no/request"), **bluez):
    """``test(link, bus, dial)``; ``dial()`` connects the laptop and returns its reader and writer."""

    async def main():
        bus = FakeBus(FakeBlueZ(**bluez))
        bus.now = 0.0

        async def connect():
            bus.connected = True
            return bus

        async def echo(name, reader, writer):
            while data := await reader.read(100):
                writer.write(name.encode() + b":" + data)

        link = BluetoothSerial(connect, clock=lambda: bus.now, rfkill=rfkill, unblock=unblock)
        link._socket = lambda fd: bus.pi_end  # an fd of a test's socket cannot be passed on every system

        async def dial():
            mine, bus.pi_end = socket.socketpair()
            answer = bus.from_bluez(PROFILE_PATH, "NewConnection", "oha{sv}", [LAPTOP, 0, {}], fds=[0])
            assert answer.message_type is MessageType.METHOD_RETURN
            mine.setblocking(False)
            return await asyncio.open_connection(sock=mine)

        await link.start(echo)
        await link.status()
        try:
            await asyncio.wait_for(test(link, bus, dial), 10)
        finally:
            await link.stop()

    asyncio.run(main())


def test_the_pi_is_hidden_until_pairing_is_opened():
    async def test(link, bus, dial):
        a = bus.bluez.adapter
        assert a["Powered"] and not a["Pairable"] and not a["Discoverable"]
        await link.pair(True)
        assert a["Pairable"] and a["Discoverable"] and a["PairableTimeout"] == a["DiscoverableTimeout"] == 180
        assert (await link.status())["pairing"] == 180
        await link.pair(False)
        assert not a["Pairable"] and not a["Discoverable"] and (await link.status())["pairing"] == 0

    run(test)


def rfkill_folder(tmp_path, soft):
    for name, kind, state in (("rfkill0", "bluetooth", soft), ("rfkill1", "wlan", "1")):
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / "type").write_text(kind + "\n")
        (tmp_path / name / "soft").write_text(state + "\n")
    return tmp_path


def test_blocked_bluetooth_is_unblocked_by_systemd(tmp_path):
    folder, request = rfkill_folder(tmp_path / "rfkill", "1"), tmp_path / "request"

    async def test(link, bus, dial):
        assert "blocked (rfkill)" in (await link.status())["problem"]
        assert request.read_text() == "bluetooth" and not bus.bluez.adapter["Powered"]
        # What piscu-lan-bluetooth.service does, as root:
        request.unlink()
        (folder / "rfkill0" / "soft").write_text("0\n")
        await link._check()
        assert bus.bluez.adapter["Powered"] and not (await link.status())["problem"]

    run(test, rfkill=folder, unblock=request)


def test_only_bluetooth_counts():
    from piscu_lan.bluetooth import blocked

    assert not blocked(Path("/no/rfkill"))


def test_a_paired_device_gets_the_port():
    async def test(link, bus, dial):
        r, w = await dial()
        w.write(b"ID;")
        assert await r.read(100) == b"Laptop:ID;"
        assert (await link.status())["devices"] == [{"address": "AA:BB:CC:DD:EE:FF", "name": "Laptop", "connected": True}]
        await link.forget("AA:BB:CC:DD:EE:FF")
        assert await r.read() == b""  # hung up
        w.close()
        assert (await link.status())["devices"] == []

    run(test)


@pytest.mark.parametrize("state", [{"paired": False}, {"trusted": False}])
def test_a_device_that_was_not_paired_here_is_hung_up(state):
    async def test(link, bus, dial):
        r, w = await dial()
        assert await r.read() == b""
        w.close()
        assert (await link.status())["devices"] == []

    run(test, **state)


def test_pairing_needs_a_yes_in_the_web_interface():
    async def test(link, bus, dial):
        def ask():
            return bus.from_bluez(AGENT_PATH, "RequestConfirmation", "ou", [LAPTOP, 4321])

        assert ask().error_name == "org.bluez.Error.Rejected"  # not open
        await link.pair(True)
        assert ask() is True
        assert (await link.status())["question"] == {"name": "Laptop", "code": "004321"}
        await link.answer(False)
        assert bus.sent[-1].message_type is MessageType.ERROR and not bus.bluez.laptop["Trusted"]
        ask()
        await link.answer(True)
        assert bus.sent[-1].message_type is MessageType.METHOD_RETURN and bus.bluez.laptop["Trusted"]
        assert (await link.status())["question"] is None
        ask()
        bus.from_bluez(AGENT_PATH, "Cancel", "", [])
        with pytest.raises(BluetoothError):
            await link.answer(True)
        bus.now = 181
        assert ask().error_name == "org.bluez.Error.Rejected"

    run(test, trusted=False)


def test_a_device_without_a_screen_and_other_callers():
    async def test(link, bus, dial):
        await link.pair(True)
        assert bus.from_bluez(AGENT_PATH, "RequestAuthorization", "o", [LAPTOP], sender=":1.66").error_name
        assert bus.from_bluez(AGENT_PATH, "RequestPinCode", "o", [LAPTOP]).error_name
        assert bus.from_bluez(AGENT_PATH, "RequestAuthorization", "o", [LAPTOP]) is True
        assert (await link.status())["question"] == {"name": "Laptop", "code": ""}

    run(test)


def test_registers_again_after_a_restart_of_bluez():
    async def test(link, bus, dial):
        bus.owner = ""
        assert "not running" in (await link.status())["problem"]
        bus.owner = ":1.20"
        assert (await link.status())["problem"] == ""
        assert bus.bluez.calls.count("RegisterProfile") == 2
        await link.status()
        assert bus.bluez.calls.count("RegisterProfile") == 2
        bus.bluez.objects.pop(HCI)
        assert "no Bluetooth found" in (await link.status())["problem"]
        with pytest.raises(BluetoothError):
            await link.pair(True)

    run(test)


# -------------------------------------------------------- sharing the radio


def test_network_or_bluetooth_one_at_a_time():
    async def main():
        base = free_udp_base()
        cfg = parse({"network": {"bind": "127.0.0.1", "base_port": base}, **ACCOUNT})
        radio = SimulatedRadio("FTDX10")
        async with ScuLanServer(cfg.server, radio) as server:

            async def dial(name="Laptop"):
                mine, theirs = socket.socketpair()
                for s in (mine, theirs):
                    s.setblocking(False)
                r, w = await asyncio.open_connection(sock=theirs)

                async def serve():
                    await server.serve_serial(name, r, w)
                    w.close()

                return *await asyncio.open_connection(sock=mine), asyncio.create_task(serve())

            r, w, task = await dial()
            w.write(b"I")
            w.write(b"D;FA;")
            assert await r.readuntil(b";") == b"ID0761;"
            assert (await r.readuntil(b";")).startswith(b"FA")
            # The network and a second device have to wait.
            with pytest.raises(Exception):
                async with ScuLanClient("127.0.0.1", base, "op", "x"):
                    pass
            r2, w2, task2 = await dial("Phone")
            assert await r2.read() == b""
            w2.close()
            # Hanging up while transmitting stops that.
            w.write(b"TX1;ID;")
            await r.readuntil(b"ID0761;")
            assert server.sessions.ptt.keyed
            w.close()
            await asyncio.gather(task, task2)
            assert not server.sessions.ptt.keyed and not server.sessions.serial
            await asyncio.sleep(1.1)  # the server ignores an address for a while after a wrong login
            async with ScuLanClient("127.0.0.1", base, "op", "x") as c:
                assert await c.query("TX;") == "TX0;"
                r3, w3, task3 = await dial()
                assert await r3.read() == b""  # now Bluetooth has to wait
                w3.close()
                await task3

    asyncio.run(asyncio.wait_for(main(), 30))


def test_answers_to_the_guards_own_question_are_recognised():
    guard = PttGuard(PttConfig())
    guard.arm_confirm(0)
    assert guard.tick(1, None).endswith("TX;")
    assert guard.from_radio("FA014200000;") is False
    assert guard.from_radio("TX0;") is True
    assert guard.from_radio("TX0;") is False  # the program asked this itself
    # A long transmission is stopped without keepalives too.
    guard.from_client("TX1;", 10)
    assert guard.tick(100, None) == ""
    assert guard.tick(190, None) == "TX0;"


def test_web_interface(tmp_path):
    async def test(app, browser, path):
        assert (await browser("/api/bluetooth"))[0] == 401
        app.config = parse(app.data)  # with_app leaves the accounts out
        await browser("/api/login", {"username": "op", "password": "x"})
        assert await browser("/api/bluetooth") == (200, {"enabled": False})
        assert (await browser("/api/bluetooth/pair", {"on": True}))[0] == 409
        bus = FakeBus(FakeBlueZ())

        async def connect():
            return bus

        build = app.build

        def with_bluetooth(cfg):
            server = build(cfg)
            server.bluetooth = BluetoothSerial(connect) if cfg.bluetooth.enabled else None
            return server

        app.build = with_bluetooth
        assert (await browser("/api/settings", {"bluetooth": True}))[0] == 200
        assert "[bluetooth]\nenabled = true" in path.read_text()
        assert (await browser("/api/bluetooth/pair", {"on": True}))[0] == 200
        state = (await browser("/api/bluetooth"))[1]
        assert state["enabled"] and state["pairing"] > 170 and state["devices"][0]["name"] == "Laptop"
        assert (await browser("/api/bluetooth/answer", {"yes": True}))[0] == 409
        assert (await browser("/api/bluetooth/forget", {"address": "AA:BB:CC:DD:EE:FF"}))[0] == 200
        app.server.sessions.serial = "Laptop"
        assert (await browser("/api/status"))[1]["client"] == {"ip": "Bluetooth", "user": "Laptop"}
        app.server.sessions.serial = ""

    with_app(tmp_path, test, f'[network]\nbind = "127.0.0.1"\nbase_port = {free_udp_base()}\n[[account]]\nusername = "op"\npassword = "x"\n')


# ------------------------------------------------------------ a real D-Bus


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("dbus-daemon"), reason="needs dbus-daemon")
def test_over_a_real_bus():
    """The same fake BlueZ, but with D-Bus itself in between, also for passing the socket."""
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address=1"], stdout=subprocess.PIPE, text=True
    )
    address = daemon.stdout.readline().strip()

    async def main():
        from dbus_fast.aio import MessageBus

        async def connect():
            return await MessageBus(address, negotiate_unix_fd=True).connect()

        fake, bluez = FakeBlueZ(), await connect()
        callers = []

        def handle(msg):
            if msg.message_type is MessageType.METHOD_CALL and msg.destination in ("org.bluez", bluez.unique_name):
                callers.append(msg.sender)
                return fake.answer(msg)

        bluez.add_message_handler(handle)
        await bluez.request_name("org.bluez")

        async def echo(name, reader, writer):
            while data := await reader.read(100):
                writer.write(name.encode() + b":" + data)

        link = BluetoothSerial(connect)
        await link.start(echo)
        assert (await link.status())["problem"] == ""
        mine, theirs = socket.socketpair()
        reply = await bluez.call(
            Message(destination=callers[0], path=PROFILE_PATH, interface="org.bluez.Profile1", member="NewConnection",
                    signature="oha{sv}", body=[LAPTOP, 0, {}], unix_fds=[theirs.fileno()])
        )
        assert reply.message_type is MessageType.METHOD_RETURN
        mine.setblocking(False)
        r, w = await asyncio.open_connection(sock=mine)
        w.write(b"ID;")
        assert await r.read(100) == b"Laptop:ID;"
        # Like BlueZ, "theirs" is still open here: the Pi must really hang up.
        await link.stop()
        assert await r.read() == b""
        w.close()
        theirs.close()
        bluez.disconnect()

    try:
        asyncio.run(asyncio.wait_for(main(), 20))
    finally:
        daemon.terminate()
        daemon.wait()
