"""Signs of life for systemd."""

import asyncio
import time

from piscu_lan import watchdog


def run(monkeypatch, usec, body):
    sent = []
    monkeypatch.setattr(watchdog, "notify", sent.append)
    if usec:
        monkeypatch.setenv("WATCHDOG_USEC", str(usec))
    else:
        monkeypatch.delenv("WATCHDOG_USEC", raising=False)

    async def main():
        stop = asyncio.Event()
        task = asyncio.create_task(watchdog.run_until(stop))
        await body(sent)
        stop.set()
        await asyncio.wait_for(task, 1)

    asyncio.run(main())
    return sent


def test_signs_of_life_stop_when_the_program_hangs(monkeypatch):
    async def body(sent):
        await asyncio.sleep(0.5)
        assert sent.count("WATCHDOG=1") >= 3
        before = len(sent)
        time.sleep(0.5)  # blocks the event loop
        assert len(sent) == before

    sent = run(monkeypatch, 200_000, body)
    assert sent[0] == "READY=1" and sent[-1] == "STOPPING=1"


def test_without_watchdog(monkeypatch):
    async def body(sent):
        await asyncio.sleep(0.1)

    assert run(monkeypatch, 0, body) == ["READY=1", "STOPPING=1"]


def test_without_systemd(monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    watchdog.notify("READY=1")
