"""A minimal SCU-LAN10 client, following the spec's 7-phase handshake.

Used by the tests, and as ``piscu-client`` to try an emulator (or a real
SCU-LAN10) from the command line::

    piscu-client 192.168.49.1 FA; MD0; ID;
    piscu-client 192.168.49.1 --listen 10 --record rx.wav --scope
    piscu-client 192.168.49.1 --transmit tx.wav      # keys the radio!
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Callable, Iterable

from .protocol import Channel, MsgType, Packet, ProtocolError, SeqCounter, decode, encode
from .protocol import messages as m
from .protocol.constants import (
    AUTH_KEY,
    AUTH_SEQ,
    DEFAULT_BASE_PORT,
    DEFAULT_PASSWORD,
    DEFAULT_USERNAME,
    INIT_PACKETS,
    SETUP_ID_AUDIO,
    SETUP_ID_CAT,
)

log = logging.getLogger(__name__)

PORTS = (Channel.CTRL, Channel.CAT, Channel.AUDIO, Channel.SCOPE)


class LoginError(ConnectionError):
    pass


class _ClientProtocol(asyncio.DatagramProtocol):
    def __init__(self, client: ScuLanClient, port: Channel) -> None:
        self.client = client
        self.port = port

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        try:
            packet = decode(data)
        except ProtocolError:
            return
        self.client._on_packet(self.port, packet)


class ScuLanClient:
    def __init__(
        self,
        host: str,
        base_port: int = DEFAULT_BASE_PORT,
        username: str = DEFAULT_USERNAME,
        password: str = DEFAULT_PASSWORD,
        step_delay: float = 0.15,
        timeout: float = 3.0,
        keepalive_interval: float = 1.0,
        ports: dict[Channel, int] | None = None,
    ) -> None:
        self.host = host
        self.ports = ports or {c: base_port + c.port_offset for c in PORTS}
        self.username = username
        self.password = password
        self.step_delay = step_delay
        self.timeout = timeout
        self.keepalive_interval = keepalive_interval
        self.session_id: int | None = None
        self.capabilities: bytes | None = None
        self.on_cat: Callable[[str], None] | None = None
        self.on_audio: Callable[[m.AudioFrame], None] | None = None
        self.on_scope: Callable[[bytes], None] | None = None
        self.cat_responses: asyncio.Queue[str] = asyncio.Queue()
        self.audio_frames = 0
        self.scope_frames = 0
        self._transports: dict[Channel, asyncio.DatagramTransport] = {}
        self._seq = {c: SeqCounter() for c in PORTS}
        self._cmd_seq = SeqCounter()
        self._tx_audio_seq = SeqCounter(0xFF)
        self._last_body: dict[Channel, bytes] = {}
        self._waiters: dict[tuple[Channel, MsgType], asyncio.Future[Packet]] = {}
        self._keepalive: asyncio.Task | None = None

    # -------------------------------------------------------------- plumbing

    def _on_packet(self, port: Channel, packet: Packet) -> None:
        fut = self._waiters.pop((port, packet.msg_type), None)
        if fut is not None and not fut.done():
            fut.set_result(packet)
            return
        if port in (Channel.CAT, Channel.AUDIO) and packet.msg_type is MsgType.DATA_RESPONSE:
            if packet.body == self._last_body.get(port):
                return  # the unit sends everything twice
            self._last_body[port] = packet.body
        if port is Channel.CAT and packet.msg_type is MsgType.DATA_RESPONSE:
            try:
                text = m.parse_cat_response(packet.body).text
            except ProtocolError:
                return
            self.cat_responses.put_nowait(text)
            if self.on_cat:
                self.on_cat(text)
        elif port is Channel.AUDIO and packet.msg_type is MsgType.DATA_RESPONSE:
            try:
                frame = m.parse_rx_audio(packet.body)
            except ProtocolError:
                return
            self.audio_frames += 1
            if self.on_audio:
                self.on_audio(frame)
        elif port is Channel.SCOPE and packet.msg_type is MsgType.DATA_RESPONSE:
            self.scope_frames += 1
            if self.on_scope:
                self.on_scope(packet.body)

    def _send(self, port: Channel, channel_id: Channel, msg_type: MsgType, body: bytes) -> None:
        self._transports[port].sendto(encode(self._seq[port].next(), channel_id, msg_type, body))

    async def _request(
        self, port: Channel, channel_id: Channel, msg_type: MsgType, body: bytes, expect: MsgType
    ) -> Packet:
        fut = asyncio.get_running_loop().create_future()
        self._waiters[(port, expect)] = fut
        self._send(port, channel_id, msg_type, body)
        try:
            return await asyncio.wait_for(fut, self.timeout)
        except TimeoutError:
            raise LoginError(f"no {expect.name} on {port.name} port") from None
        finally:
            self._waiters.pop((port, expect), None)

    async def _pause(self) -> None:
        if self.step_delay:
            await asyncio.sleep(self.step_delay)

    # ------------------------------------------------------------------ API

    async def connect(self) -> int:
        loop = asyncio.get_running_loop()
        for ch in PORTS:
            t, _ = await loop.create_datagram_endpoint(
                lambda ch=ch: _ClientProtocol(self, ch),
                remote_addr=(self.host, self.ports[ch]),
            )
            self._transports[ch] = t

        ctrl = self._transports[Channel.CTRL]
        for pkt in INIT_PACKETS:  # phase 1
            ctrl.sendto(pkt)
        self._seq[Channel.CTRL] = SeqCounter(len(INIT_PACKETS))

        # phase 2-3
        fut = loop.create_future()
        self._waiters[(Channel.CTRL, MsgType.AUTH_RESPONSE)] = fut
        ctrl.sendto(
            encode(
                self._seq[Channel.CTRL].next(),
                Channel.CTRL,
                MsgType.AUTH,
                m.build_auth_request(self.username, self.password),
                key=AUTH_KEY,
            )
        )
        assert self._seq[Channel.CTRL].value == AUTH_SEQ
        try:
            reply = await asyncio.wait_for(fut, self.timeout)
        except TimeoutError:
            await self.close()
            raise LoginError("no auth response (wrong user/password, or no unit at this address)") from None
        auth = m.parse_auth_response(reply.body)
        sid = self.session_id = auth.session_id
        self.capabilities = auth.capabilities

        try:
            # phase 4
            await self._request(Channel.CTRL, Channel.CAT, MsgType.SETUP, m.build_continuation(sid), MsgType.SETUP_ACK)
            await self._pause()
            # phase 5 (the setup's channel id names the *next* channel)
            await self._request(Channel.CAT, Channel.CAT, MsgType.PORT_INIT, m.build_port_init(sid), MsgType.PORT_INIT_ACK)
            await self._request(Channel.CTRL, Channel.AUDIO, MsgType.SETUP, m.build_setup(sid, SETUP_ID_CAT), MsgType.SETUP_ACK)
            await self._pause()
            await self._request(Channel.AUDIO, Channel.AUDIO, MsgType.PORT_INIT, m.build_port_init(sid), MsgType.PORT_INIT_ACK)
            await self._request(Channel.CTRL, Channel.SCOPE, MsgType.SETUP, m.build_setup(sid, SETUP_ID_AUDIO), MsgType.SETUP_ACK)
            await self._pause()
            await self._request(Channel.SCOPE, Channel.SCOPE, MsgType.PORT_INIT, m.build_port_init(sid), MsgType.PORT_INIT_ACK)
        except LoginError:
            await self.close()
            raise

        self.send_keepalives()  # phase 6
        self._keepalive = asyncio.create_task(self._keepalive_loop())
        return sid

    def send_keepalives(self) -> None:
        for ch in PORTS:
            self._send(ch, ch, MsgType.KEEPALIVE, m.KEEPALIVE_BODY)

    async def _keepalive_loop(self) -> None:
        while True:
            await asyncio.sleep(self.keepalive_interval)
            self.send_keepalives()

    def send_cat(self, text: str) -> None:
        """Send a CAT command, twice with the same cmd_seq, like FT-Control."""
        if self.session_id is None:
            raise RuntimeError("not connected")
        body = m.build_cat_command(self.session_id, self._cmd_seq.next(), text)
        self._send(Channel.CAT, Channel.CAT, MsgType.DATA, body)
        self._send(Channel.CAT, Channel.CAT, MsgType.DATA, body)

    def send_tx_audio(self, pcm: bytes) -> None:
        """Send 10 ms of 16 kHz stereo PCM (640 bytes) to transmit."""
        if self.session_id is None:
            raise RuntimeError("not connected")
        frame = m.AudioFrame(frame_seq=self._tx_audio_seq.next(), pcm=pcm)
        body = m.build_tx_audio(self.session_id, frame)
        for _ in range(2):  # like Yaesu's own software
            self._send(Channel.AUDIO, Channel.AUDIO, MsgType.DATA, body)

    def open_audio(self, codec: int = 1, sample_rate: int = 16000) -> None:
        """Choose the audio format: codec 1 is PCM, 3 is u-Law."""
        if self.session_id is None:
            raise RuntimeError("not connected")
        body = m.build_audio_open(self.session_id, codec, sample_rate)
        for _ in range(2):
            self._send(Channel.AUDIO, Channel.AUDIO, MsgType.DATA, body)

    async def transmit(self, chunks: Iterable[bytes]) -> None:
        """Key the radio, send 10 ms chunks in real time, unkey."""
        loop = asyncio.get_running_loop()
        self.send_cat("TX1;")
        try:
            start = loop.time()
            for i, pcm in enumerate(chunks):
                await asyncio.sleep(max(0.0, start + i * 0.01 - loop.time()))
                self.send_tx_audio(pcm)
        finally:
            self.send_cat("TX0;")

    async def query(self, text: str, timeout: float | None = None) -> str:
        """Send a CAT query and return the first reply with the same 2-letter prefix."""
        self.send_cat(text)
        prefix = text[:2]
        deadline = asyncio.get_running_loop().time() + (timeout or self.timeout)
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"no reply to {text!r}")
            reply = await asyncio.wait_for(self.cat_responses.get(), remaining)
            if reply.startswith(prefix) or reply == "?;":
                return reply

    async def stop_keepalives(self) -> None:
        if self._keepalive is not None:
            self._keepalive.cancel()
            await asyncio.gather(self._keepalive, return_exceptions=True)
            self._keepalive = None

    async def close(self) -> None:
        await self.stop_keepalives()
        for t in self._transports.values():
            t.close()
        self._transports.clear()

    async def __aenter__(self) -> ScuLanClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()


SCOPE_CHARS = " .:-=+*#%@"


def scope_ascii(body: bytes, width: int = 72) -> str:
    """Render one scope line as text (inverted values: 0 = strongest)."""
    bins = m.scope_main_row(body)
    if not bins:
        return ""
    out = []
    for col in range(width):
        lo = col * len(bins) // width
        hi = max(lo + 1, (col + 1) * len(bins) // width)
        strongest = min(bins[lo:hi])
        level = (255 - strongest) / 255  # 0 weak .. 1 strong
        out.append(SCOPE_CHARS[min(len(SCOPE_CHARS) - 1, int(level * len(SCOPE_CHARS)))])
    return "".join(out)


async def _run(args: argparse.Namespace) -> int:
    import time
    import wave

    client = ScuLanClient(args.host, args.port, args.user, args.password)
    tx_source = None
    if args.transmit:
        from .audio import WavFileAudio

        try:
            tx_source = WavFileAudio(args.transmit)
        except (OSError, EOFError, ValueError, wave.Error) as exc:
            print(f"--transmit: {exc}")
            return 2
    wav = None
    dump = None
    if args.record:
        wav = wave.open(args.record, "wb")
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        client.on_audio = lambda f: wav.writeframes(f.pcm)
    last_scope: list[bytes] = []

    def on_scope(body: bytes) -> None:
        last_scope[:] = [body]
        if dump is not None:
            dump.write(body)

    client.on_scope = on_scope
    try:
        sid = await client.connect()
    except LoginError as exc:
        print(f"login failed: {exc}")
        return 1
    if args.scope_dump:
        dump = open(args.scope_dump, "ab")
    print(f"connected, session 0x{sid:02x}, capabilities {client.capabilities.hex(' ')}")
    client.on_cat = None if args.quiet else (lambda t: print(f"< {t}"))
    try:
        for cmd in args.commands:
            cmd = cmd if cmd.endswith(";") else cmd + ";"
            print(f"> {cmd}")
            client.send_cat(cmd)
            await asyncio.sleep(0.3)
        if tx_source is not None:
            print(f"transmitting {args.transmit}")
            await client.transmit(tx_source.chunks())
            print("receiving")
        t_end = time.monotonic() + args.listen
        a0, s0, t0 = client.audio_frames, client.scope_frames, time.monotonic()
        while (left := t_end - time.monotonic()) > 0:
            await asyncio.sleep(min(1.0, left))
            if args.scope and last_scope:
                print(f"|{scope_ascii(last_scope[0])}|")
        dt = max(1e-6, time.monotonic() - t0)
        print(
            f"received {client.audio_frames} audio packets ({(client.audio_frames - a0) / dt:.0f}/s), "
            f"{client.scope_frames} scope frames ({(client.scope_frames - s0) / dt:.1f}/s)"
        )
    finally:
        await client.close()
        if wav is not None:
            wav.close()
            print(f"audio written to {args.record}")
        if dump is not None:
            dump.close()
            print(f"scope frames appended to {args.scope_dump}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="piscu-client", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("host")
    ap.add_argument("commands", nargs="*", help="CAT commands, e.g. FA; MD0;")
    ap.add_argument("-p", "--port", type=int, default=DEFAULT_BASE_PORT, help="base UDP port")
    ap.add_argument("-u", "--user", default=DEFAULT_USERNAME)
    ap.add_argument("-P", "--password", default=DEFAULT_PASSWORD)
    ap.add_argument("--listen", type=float, default=1.0, help="seconds to stay connected after the commands")
    ap.add_argument("--record", metavar="WAV", help="write received RX audio to a 16 kHz stereo WAV file")
    ap.add_argument("--transmit", metavar="WAV", help="key the radio and transmit a 16 kHz 16-bit WAV file once")
    ap.add_argument("--scope", action="store_true", help="print the scope as text once per second")
    ap.add_argument("--scope-dump", metavar="FILE", help="append raw 4096-byte scope frames to FILE")
    ap.add_argument("-q", "--quiet", action="store_true", help="do not print CAT replies")
    args = ap.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
