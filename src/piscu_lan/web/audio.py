"""Sound in the browser: the radio's RX audio to every listener, and PTT with microphone audio back.

RX: the main receiver (channel 0) of each 10 ms chunk, two chunks per message: 20 ms of 16 kHz S16LE
mono, 640 bytes. A browser that cannot keep up loses messages rather than falling behind.

TX: only for the panel that has control (web/rig.py), and only with transmit audio on in the
settings. The browser sends {"ptt": 1} when the key goes down and repeats it every 250 ms while it
is held (a dead man's switch); after DEAD_MAN seconds without it the Pi unkeys. Keying goes through
the server's PttGuard, so its longest transmission and its confirmation apply as for any client.
While keyed, binary messages from the browser are microphone audio, 16 kHz S16LE mono.
"""

from __future__ import annotations

import asyncio
import logging
from array import array
from collections.abc import Callable

from ..server.udp import ScuLanServer

log = logging.getLogger(__name__)

#: Two 10 ms chunks per message.
CHUNKS_PER_MESSAGE = 2
#: Messages waiting for one browser at most (0.5 s); more are dropped.
QUEUE = 25
#: Unkey when the held PTT key was not repeated for this long (s).
DEAD_MAN = 1.0
#: The longest microphone message: 200 ms.
MAX_TX_MESSAGE = 16000 * 2 // 5


class Refused(Exception):
    """A PTT request that cannot be done now; the text says why."""


class Listener:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(QUEUE)
        self.dropped = 0
        self.stopped = False  # the Pi ended its transmission and the key is not released yet
        self._part = b""

    def chunk(self, mono: bytes) -> None:
        self._part += mono
        if len(self._part) < len(mono) * CHUNKS_PER_MESSAGE:
            return
        message, self._part = self._part, b""
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            self.dropped += 1


class AudioHub:
    def __init__(self, server: Callable[[], ScuLanServer | None], may_transmit: Callable[[], str]) -> None:
        """``may_transmit`` returns "" when the web may key the radio now, else why not."""
        self._server = server
        self._may_transmit = may_transmit
        self.listeners: set[Listener] = set()
        self._attached: ScuLanServer | None = None
        #: The listener that keys the radio, and when it last said so.
        self.keyer: Listener | None = None
        self._held_at = 0.0
        self._watch: asyncio.Task | None = None

    def attach(self) -> None:
        """Listen to the RX audio of the server running now (a new one after each settings change)."""
        server = self._server()
        if server is self._attached:
            return
        if self._attached is not None and self._feed in self._attached.audio_listeners:
            self._attached.audio_listeners.remove(self._feed)
        self._attached = server
        if server is not None:
            server.audio_listeners.append(self._feed)

    def _feed(self, chunk: bytes) -> None:
        if not self.listeners or self._attached.user:  # another client has the radio: the sound is only for that one
            return
        mono = array("h", chunk)[0::2].tobytes()  # channel 0: the main receiver
        for listener in self.listeners:
            listener.chunk(mono)

    def join(self) -> Listener:
        self.attach()
        listener = Listener()
        self.listeners.add(listener)
        return listener

    def leave(self, listener: Listener) -> None:
        self.listeners.discard(listener)
        if self.keyer is listener:
            self.unkey("the page closed")

    # ------------------------------------------------------------------ PTT

    @property
    def keyed(self) -> bool:
        server = self._server()
        return self.keyer is not None and server is not None and server.sessions.ptt.keyed

    def ptt(self, listener: Listener, on: bool) -> bool:
        """The PTT key of one page: pressed, still held (on again), or released. Returns whether keyed."""
        loop = asyncio.get_running_loop()
        server = self._server()
        if not on:
            listener.stopped = False
            if self.keyer is listener:
                self.unkey("released")
            return False
        if self.keyer is listener and self.keyed:
            self._held_at = loop.time()
            server.web_alive()
            return True
        if self.keyer is not None and self.keyer is not listener:
            raise Refused("another page is transmitting")
        if self.keyer is listener:
            self._stopped()
        if listener.stopped:  # the page repeats a held key: without this it would be on the air again
            raise Refused("the Pi stopped the transmission: release the key and press it again")
        why = self._may_transmit()
        if why:
            raise Refused(why)
        assert server is not None
        if not server.web_ptt(True):
            raise Refused("the radio did not key: release the key and press it again")
        self.keyer, self._held_at = listener, loop.time()
        log.info("web PTT: transmitting")
        if self._watch is None or self._watch.done():
            self._watch = asyncio.create_task(self._dead_man(), name="web-ptt")
        return True

    def unkey(self, reason: str) -> None:
        if self.keyer is None:
            return
        self.keyer = None
        server = self._server()
        if server is not None:
            server.web_ptt(False)
        log.info("web PTT: receiving (%s)", reason)

    def _stopped(self) -> None:
        """The guard ended the transmission (longest transmission, high SWR), or control ended."""
        if self.keyer is not None:
            self.keyer.stopped = True
            self.unkey("stopped by the Pi")

    async def _dead_man(self) -> None:
        loop = asyncio.get_running_loop()
        while self.keyer is not None:
            if not self.keyed:
                self._stopped()
                return
            if loop.time() - self._held_at > DEAD_MAN:
                self.unkey(f"the key was not held for {DEAD_MAN:g} s")
                return
            await asyncio.sleep(0.1)

    def microphone(self, listener: Listener, pcm: bytes) -> None:
        """Audio from the page's microphone; used only while that page keys the radio."""
        server = self._server()
        if self.keyer is listener and server is not None and len(pcm) % 2 == 0 and len(pcm) <= MAX_TX_MESSAGE:
            server.web_tx_audio(pcm)
