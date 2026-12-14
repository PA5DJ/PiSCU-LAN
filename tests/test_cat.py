"""CAT frame splitting, the simulated radio and the serial transport."""

import asyncio

import pytest

from piscu_lan.cat import FrameSplitter, SerialTransport, SimulatedRadio


def test_splitter_handles_partial_and_multiple_frames():
    s = FrameSplitter()
    assert s.feed(b"FA0140") == []
    assert s.feed(b"74000;MD02;RM1") == ["FA014074000;", "MD02;"]
    assert s.feed(b"123000;") == ["RM1123000;"]


def test_splitter_strips_noise_and_limits_garbage():
    s = FrameSplitter(max_len=16)
    assert s.feed(b"\r\nID0670;\x00;") == ["ID0670;"]
    assert s.feed(b"x" * 40) == []
    assert s.feed(b"PS1;") == ["PS1;"]


@pytest.mark.parametrize(
    "cmd, reply",
    [
        ("FA;", "FA014074000;"),
        ("FB;", "FB007074000;"),
        ("MD0;", "MD02;"),
        ("ID;", "ID0670;"),
        ("PS;", "PS1;"),
        ("TX;", "TX0;"),
        ("AI;", "AI0;"),
        ("XX;", "?;"),
        ("FA123;", "?;"),
    ],
)
def test_simulator_queries(cmd, reply):
    assert SimulatedRadio().execute(cmd) == reply


def test_simulator_set_and_read_back():
    r = SimulatedRadio("FT-710")
    assert r.execute("ID;") == "ID0800;"
    assert r.execute("FA007030000;") is None
    assert r.execute("FA;") == "FA007030000;"
    assert r.execute("MD03;") is None and r.execute("MD0;") == "MD03;"
    assert r.execute("TX1;") is None and r.execute("TX;") == "TX1;"
    assert r.execute("RM1;").startswith("RM1") and len(r.execute("RM1;")) == 10
    assert r.execute("IF;").startswith("IF001007030000")


def test_simulator_power_off_is_silent():
    r = SimulatedRadio()
    r.execute("PS0;")
    assert r.execute("FA;") is None
    assert r.execute("PS;") == "PS0;"
    r.execute("PS1;")
    assert r.execute("FA;") == "FA014074000;"


def test_simulator_transport_and_auto_info():
    async def run():
        got: list[bytes] = []
        r = SimulatedRadio(latency=0)
        await r.open(got.append)
        await r.write(b"FA;ID;")
        await r.write(b"AI1;FA003573000;")
        await asyncio.sleep(0.01)
        await r.close()
        return got, r.received

    got, received = asyncio.run(run())
    assert got == [b"FA014074000;", b"ID0670;", b"FA003573000;"]
    assert received == ["FA;", "ID;", "AI1;", "FA003573000;"]


def test_serial_transport_over_loopback():
    """pyserial's loop:// echoes what is written, which exercises read and write."""

    async def run():
        got: list[bytes] = []
        t = SerialTransport("loop://", baudrate=38400)
        await t.open(got.append)
        assert t.connected
        await t.write(b"FA;")
        await t.write(b"MD0;")
        for _ in range(50):
            if b"".join(got) == b"FA;MD0;":
                break
            await asyncio.sleep(0.02)
        await t.close()
        return b"".join(got)

    assert asyncio.run(run()) == b"FA;MD0;"


def test_serial_transport_missing_port_keeps_retrying():
    async def run():
        t = SerialTransport("/dev/does-not-exist-piscu", retry=0.05)
        await t.open(lambda d: None)
        assert not t.connected
        await t.write(b"FA;")  # dropped, no exception
        await asyncio.sleep(0.15)
        await t.close()

    asyncio.run(run())
