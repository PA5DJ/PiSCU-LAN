"""asyncio UDP server: four sockets, the session manager and the CAT link."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..audio.sinks import AudioSink
from ..audio.sources import AudioSource, mono_to_stereo
from ..bluetooth import BluetoothSerial
from ..cat.transport import CatTransport, FrameSplitter
from ..scope.sources import ScopeSource
from ..protocol import Channel, MsgType, ProtocolError, decode
from ..within import within
from .gaps import GapMeter
from .session import (
    Action,
    CatTable,
    CatToRadio,
    CatToSerial,
    Send,
    SessionConfig,
    SessionEnded,
    SessionManager,
    SessionStarted,
    TxAudioToRadio,
    TxState,
)
from .sockets import open_udp

log = logging.getLogger(__name__)

#: Bytes waiting for a program on the serial link before it is cut off.
MAX_SERIAL_BACKLOG = 65536
#: Sound comes every 10 or 20 ms. Longer pauses than this are worth a line in the log.
MAX_PAUSE = 0.06
REPORT_INTERVAL = 60.0
PORT_ORDER = (Channel.CTRL, Channel.CAT, Channel.AUDIO, Channel.SCOPE)


@dataclass(frozen=True, slots=True)
class ServerConfig:
    session: SessionConfig
    bind: str = "0.0.0.0"
    #: UDP port of the control channel.
    base_port: int = 50000
    #: The other channels; 0 = the ports after ``base_port``.
    cat_port: int = 0
    audio_port: int = 0
    scope_port: int = 0
    #: CAT commands polled while a client is connected, e.g. meters.
    poll_commands: tuple[str, ...] = ()
    poll_interval: float = 0.1
    tick_interval: float = 0.5

    @property
    def ports(self) -> dict[Channel, int]:
        own = {Channel.CAT: self.cat_port, Channel.AUDIO: self.audio_port, Channel.SCOPE: self.scope_port}
        return {c: own.get(c) or self.base_port + c.port_offset for c in PORT_ORDER}


class _PortProtocol(asyncio.DatagramProtocol):
    def __init__(self, server: ScuLanServer, port: Channel) -> None:
        self.server = server
        self.port = port
        self.closed = asyncio.get_running_loop().create_future()

    def connection_lost(self, exc: Exception | None) -> None:
        if not self.closed.done():
            self.closed.set_result(None)

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        self.server._on_datagram(self.port, data, (addr[0], addr[1]))

    def error_received(self, exc: Exception) -> None:
        # e.g. ICMP port unreachable after the client went away
        log.debug("UDP error on %s port: %s", self.port.name, exc)


class ScuLanServer:
    """Serves the SCU-LAN10 protocol on the four UDP ports of ``config.ports``."""

    def __init__(
        self,
        config: ServerConfig,
        radio: CatTransport,
        audio: AudioSource | None = None,
        scope: ScopeSource | None = None,
        clock: Callable[[], float] = time.monotonic,
        first_session_id: int | None = None,
        tx_audio: AudioSink | None = None,
        bluetooth: BluetoothSerial | None = None,
    ) -> None:
        self.config = config
        self.tx_audio = tx_audio
        self.bluetooth = bluetooth
        self._serial_writer: asyncio.StreamWriter | None = None
        self.radio = radio
        self.audio = audio
        self.scope = scope
        self.clock = clock
        self.sessions = SessionManager(config.session, first_session_id)
        self._splitter = FrameSplitter()
        self._transports: dict[Channel, asyncio.DatagramTransport] = {}
        self._closing: list[asyncio.Future] = []
        self._tasks: list[asyncio.Task] = []
        self._poll_task: asyncio.Task | None = None
        self._radio_writes: asyncio.Queue[str] = asyncio.Queue()
        self.audio_chunks = self.scope_frames = 0  # from the radio, for the status page
        self.last_scope = b""
        self._radio_gaps, self._client_gaps = GapMeter(MAX_PAUSE), GapMeter(MAX_PAUSE)
        self._report_at = 0.0
        self.events: list[Action] = []  # session events, for tests and status
        #: Called with every CAT frame from the radio (the web panel's state).
        self.cat_listeners: list[Callable[[str], None]] = []
        #: Called with every 10 ms RX audio chunk (16 kHz S16LE stereo): the web's listeners.
        self.audio_listeners: list[Callable[[bytes], None]] = []

    @property
    def ports(self) -> dict[Channel, int]:
        return self.config.ports

    async def start(self) -> None:
        try:
            for ch, port in self.ports.items():
                transport, protocol = await open_udp(
                    lambda ch=ch: _PortProtocol(self, ch),
                    (self.config.bind, port),
                )
                self._transports[ch] = transport
                self._closing.append(protocol.closed)
        except OSError:
            await self._close_sockets()
            raise
        await self.radio.open(self._on_radio_data)
        if self.tx_audio is not None:
            await self.tx_audio.start()
        self.sessions.start(self.clock())
        # Sources run all the time; their output is dropped while no client is connected.
        if self.audio is not None:
            await self.audio.start(self._on_audio_chunk)
        if self.scope is not None:
            await self.scope.start(self._on_scope_frame)
        self._tasks.append(asyncio.create_task(self._ticker(), name="session-tick"))
        self._tasks.append(asyncio.create_task(self._radio_writer(), name="cat-writer"))
        if self.bluetooth is not None:
            await self.bluetooth.start(self.serve_serial)
        log.info(
            "listening on %s UDP %s",
            self.config.bind,
            ", ".join(f"{port} ({ch.name})" for ch, port in self.ports.items()),
        )

    async def stop(self) -> None:
        if self.bluetooth is not None:
            await self.bluetooth.stop()
        self._execute(self.sessions.close(self.clock()))
        # Let the safety command (TX0;) reach the radio before closing it.
        await self._drain_radio_writes()
        for t in [*self._tasks, *([self._poll_task] if self._poll_task else [])]:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._poll_task = None
        for source in (self.audio, self.scope, self.tx_audio):
            if source is not None:
                await source.stop()
        await self._close_sockets()
        await self.radio.close()

    async def __aenter__(self) -> ScuLanServer:
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    # ---------------------------------------------------------------- inputs

    def _on_datagram(self, port: Channel, data: bytes, addr: tuple[str, int]) -> None:
        try:
            packet = decode(data)
        except ProtocolError as exc:
            log.debug("dropped datagram on %s from %s: %s", port.name, addr, exc)
            return
        now = self.clock()
        session = self.sessions.session
        if session is not None and session.client_ip == addr[0]:
            # Some clients send no sound: then only keepalives come, once a second.
            self._client_gaps.packet(now, streaming=port is Channel.AUDIO and packet.msg_type is MsgType.DATA)
        self._execute(self.sessions.handle(port, addr, packet, now))

    def _on_radio_data(self, data: bytes) -> None:
        for frame in self._splitter.feed(data):
            for listener in self.cat_listeners:
                listener(frame)
            self._execute(self.sessions.cat_from_radio(frame))

    @property
    def user(self) -> str:
        """Who has the radio: the user of the network session, the Bluetooth program, or "" when it is free."""
        if self.sessions.serial:
            return self.sessions.serial
        s = self.sessions.session
        return (s.username or "a client") if s is not None else ""

    def web_take(self, name: str) -> None:
        """The web panel takes the radio: the network session ends, the Bluetooth link is closed,
        until web_release; other clients have to ask (web_answer)."""
        had = self.sessions.web
        self._execute(self.sessions.web_take(name, self.clock()))
        writer = self._serial_writer
        if writer is not None and not writer.is_closing():
            writer.transport.abort()  # serve_serial ends
        if not had:
            log.info("the web panel of %s has the radio", name or "the web")

    def web_release(self) -> None:
        if self.sessions.web:
            log.info("the web panel let go of the radio")
        self._execute(self.sessions.web_release(self.clock()))

    def web_ptt(self, on: bool) -> bool:
        """Key or unkey for the web panel. Returns whether the radio is keyed now."""
        self._execute(self.sessions.web_ptt(on, self.clock()))
        return self.sessions.ptt.keyed

    def web_stop(self, reason: str) -> None:
        """End the web panel's transmission, for a reason of the Pi's own."""
        self._execute(self.sessions.web_stop(reason, self.clock()))

    def web_alive(self) -> None:
        self.sessions.web_alive(self.clock())

    def web_tx_audio(self, mono: bytes) -> None:
        """Microphone audio from the web panel (16 kHz S16LE mono), only while the panel keys the radio:
        whoever has the PTT provides the audio."""
        if self.sessions.web and self.sessions.ptt.keyed and self.tx_audio is not None:
            self.tx_audio.write(mono_to_stereo(mono))

    def cat_from_web(self, text: str) -> bool:
        """CAT from the web panel, only while no other client has the radio: their answers would
        reach that client. False when it was not sent."""
        if self.user:
            return False
        if self._radio_writes.qsize() < 16:  # don't pile up behind a slow radio
            self._radio_writes.put_nowait(text)
        return True

    def _on_audio_chunk(self, pcm: bytes) -> None:
        self.audio_chunks += 1
        for listener in self.audio_listeners:
            listener(pcm)
        self._radio_gaps.packet(self.clock())
        self._execute(self.sessions.audio_chunk(pcm))

    def _on_scope_frame(self, body: bytes) -> None:
        self.scope_frames += 1
        self.last_scope = body
        self._execute(self.sessions.scope_frame(body))

    # ----------------------------------------------------------- serial link

    async def serve_serial(self, name: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Lets a program on a serial link use the CAT port, until it disconnects."""
        if self.sessions.web and not await self._ask_web(f"{name} on Bluetooth", reader):
            return
        if not self.sessions.serial_open(name):
            log.warning("%s refused on Bluetooth: the radio is in use", name)
            return
        log.info("%s connected on Bluetooth", name)
        self._serial_writer = writer
        try:
            while data := await reader.read(1024):
                self._execute(self.sessions.serial_data(data, self.clock()))
        except OSError as exc:
            log.debug("Bluetooth: %s", exc)
        finally:
            self._serial_writer = None
            self._execute(self.sessions.serial_close(self.clock()))
            log.info("%s disconnected from Bluetooth", name)

    async def _ask_web(self, who: str, reader: asyncio.StreamReader) -> bool:
        """Wait until the web panel lets go of the radio. What the program sends meanwhile is dropped: too old later."""
        self.sessions.ask(who, self.clock())
        while self.sessions.web:
            request = self.sessions.request
            if request is None or request.who != who:
                return False
            try:
                if not await within(reader.read(1024), 0.2):
                    self.sessions.request = None  # it is gone
                    return False
            except TimeoutError:
                pass
            except OSError:
                self.sessions.request = None
                return False
        return True

    def web_answer(self, yes: bool) -> None:
        """The web panel accepts or declines who wants to connect."""
        self._execute(self.sessions.answer(yes, self.clock()))

    def _to_serial(self, text: str) -> None:
        writer = self._serial_writer
        if writer is None or writer.is_closing():
            return
        if writer.transport.get_write_buffer_size() > MAX_SERIAL_BACKLOG:
            log.warning("the program on Bluetooth does not read: ending the connection")
            writer.transport.abort()
            return
        writer.write(text.encode("latin-1"))

    # --------------------------------------------------------------- actions

    def _execute(self, actions: Sequence[Action]) -> None:
        for a in actions:
            if isinstance(a, Send):
                t = self._transports.get(a.port)
                if t is not None:
                    t.sendto(a.datagram, a.addr)
            elif isinstance(a, CatToRadio):
                self._radio_writes.put_nowait(a.text)
            elif isinstance(a, CatToSerial):
                self._to_serial(a.text)
            elif isinstance(a, TxAudioToRadio):
                if self.tx_audio is not None:
                    self.tx_audio.write(a.pcm)
            elif isinstance(a, CatTable):
                self._splitter.set_binary(a.lengths)
            elif isinstance(a, TxState):
                log.info("transmitting" if a.on else "receiving")
            elif isinstance(a, SessionStarted):
                log.info("session 0x%02x started: %s@%s", a.session_id, a.username, a.client)
                self.events.append(a)
                self._client_gaps.stop()
                self._radio_gaps.stop()
                self._report_at = self.clock() + REPORT_INTERVAL
                self._start_polling()
            elif isinstance(a, SessionEnded):
                log.info("session 0x%02x ended: %s", a.session_id, a.reason)
                self.events.append(a)
                self._report_gaps()
                self._stop_polling()

    # ----------------------------------------------------------------- tasks

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(self.config.tick_interval)
            self._execute(self.sessions.tick(self.clock()))
            if self.sessions.session is not None and self.clock() >= self._report_at:
                self._report_at = self.clock() + REPORT_INTERVAL
                self._report_gaps()

    def _report_gaps(self) -> None:
        if text := self._radio_gaps.report():
            log.info("sound from the radio stuttered: %s", text)
        if text := self._client_gaps.report():
            log.info("the network to the client stuttered: %s", text)

    async def _radio_writer(self) -> None:
        while True:
            text = await self._radio_writes.get()
            try:
                await self.radio.write(text.encode("latin-1", errors="replace"))
            except Exception:  # noqa: BLE001
                log.exception("CAT write failed")
            finally:
                self._radio_writes.task_done()

    async def _drain_radio_writes(self, timeout: float = 1.0) -> None:
        try:
            await within(self._radio_writes.join(), timeout)
        except TimeoutError:
            log.warning("CAT queue not drained at shutdown")

    def _start_polling(self) -> None:
        self._stop_polling()
        if self.config.poll_commands:
            self._poll_task = asyncio.create_task(self._poller(), name="cat-poll")

    def _stop_polling(self) -> None:
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None

    async def _poller(self) -> None:
        text = "".join(self.config.poll_commands)
        while True:
            await asyncio.sleep(self.config.poll_interval)
            # Don't pile up polls behind a slow radio.
            if self._radio_writes.qsize() < 4:
                self._radio_writes.put_nowait(text)

    async def _close_sockets(self) -> None:
        """Returns when the ports are free, so a new server can start at once."""
        for t in self._transports.values():
            t.close()
        self._transports.clear()
        if self._closing:
            await asyncio.wait(self._closing, timeout=1.0)
        self._closing.clear()
