"""The protocol of 4O3A's Antenna Genius, which the PA5DJ Antenna Meister speaks too.

Lines of text over TCP: "C<seq>|<command>" is answered with one or more "R<seq>|<code>|<text>", and a change
of a port comes by itself as "S0|port <n> key=value ...". Every second a switch tells on UDP where it is.
What differs per switch is in a class of its own (genius.py, meister.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import socket

from .base import Band, Plugin, PluginError, Settings

log = logging.getLogger(__name__)

#: UDP, where the switches tell where they are, and how long to listen (s).
FIND_ADDRESS = ("0.0.0.0", 9007)
FIND_TIME = 3.0
FOUND_MAX = 20
CONNECT_TIMEOUT = 5.0
#: The longest a switch may take to answer one command (s).
ANSWER_TIMEOUT = 3.0
#: A ping this often; the Meister drops who is silent for 30 s (s).
PING = 5.0
#: The bands and antennas again this often: a change is not always told (s).
READ_AGAIN = 60.0


def fields(text: str) -> dict[str, str]:
    return dict(word.split("=", 1) for word in text.split() if "=" in word)


def is_zero(code: str) -> bool:
    return bool(code) and not code.strip("0")


class _Listen(asyncio.DatagramProtocol):
    def __init__(self, mark: str) -> None:
        self.mark, self.found = mark, {}

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        text = data[:1000].decode("ascii", "replace")
        if not text.startswith(self.mark + " ") or len(self.found) >= FOUND_MAX:
            return
        said = fields(text)
        port = said.get("port", "")
        # The address it came from: what the text says can be anything.
        self.found[addr[0]] = {
            "host": addr[0],
            "tcp": int(port) if re.fullmatch(r"[1-9]\d{0,4}", port) and int(port) < 65536 else 9007,
            "name": said.get("name", "").replace("_", " ")[:40],
            "serial": said.get("serial", "")[:40],
        }


class AgSwitch(Plugin):
    #: How its text on UDP begins, and its greeting on TCP ends.
    mark = ""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self._writer: asyncio.StreamWriter | None = None
        self._seq = 0
        self._one = asyncio.Lock()  # one command at a time: during a list the Meister drops others
        self._waiting: tuple[str, bool, list[str], asyncio.Future] | None = None
        self._told = asyncio.Event()  # a port status came in
        self._manual: dict[int, bool] = {}  # the port does what we say

    @classmethod
    async def find(cls) -> list[dict]:
        """The switches of this kind that tell on the network where they are. Only listens."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setblocking(False)
            sock.bind(FIND_ADDRESS)
        except OSError as exc:
            sock.close()
            raise PluginError(f"cannot search: {exc}") from None
        transport, listen = await asyncio.get_running_loop().create_datagram_endpoint(lambda: _Listen(cls.mark), sock=sock)
        try:
            await asyncio.sleep(FIND_TIME)
        finally:
            transport.close()
        return sorted(listen.found.values(), key=lambda one: (one["name"], one["host"]))

    # ------------------------------------------------------------ connection

    async def run(self) -> None:
        s = self.settings
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(s.host, s.tcp), CONNECT_TIMEOUT)
        except TimeoutError:
            raise PluginError(f"no answer from {s.host}") from None
        except OSError:
            raise PluginError(f"{s.host} cannot be reached") from None
        self._writer = writer
        receiving = keeping = None
        try:
            await self._greeting(reader)
            self.selected = {}
            receiving = asyncio.create_task(self._receive(reader), name=f"plugin-{self.key}-receive")
            keeping = asyncio.create_task(self._work(), name=f"plugin-{self.key}-work")
            done, _ = await asyncio.wait((receiving, keeping), return_when=asyncio.FIRST_COMPLETED)
            # What the commands ran into says more than that the connection closed: give them a moment to say it.
            if keeping not in done:
                done |= (await asyncio.wait((keeping,), timeout=0.1))[0]
            for task in (keeping, receiving):
                if task in done:
                    task.result()
        finally:
            self.connected = False
            tasks = [t for t in (receiving, keeping) if t is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._writer = None
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def _greeting(self, reader: asyncio.StreamReader) -> None:
        try:
            line = (await asyncio.wait_for(reader.readline(), ANSWER_TIMEOUT)).decode("ascii", "replace").strip()
        except TimeoutError:
            line = "?"
        if not line:
            raise PluginError("it closed the connection: perhaps too many programs are connected to it")
        if not re.fullmatch(rf"V\S+ {self.mark}( AUTH)?", line):
            raise PluginError(f"what answers there is not an {self.title}")

    async def _work(self) -> None:
        if self.settings.password:
            code, _ = await self._command(f"auth code={self.settings.password}")
            if not is_zero(code):
                raise PluginError("it refuses the password")
        await self._read_lists()
        await self._ask("sub port all")
        await self._read_ports()
        try:
            async with asyncio.timeout(ANSWER_TIMEOUT):
                while len(self.selected) < 2:
                    self._told.clear()
                    await self._told.wait()
        except TimeoutError:
            raise PluginError("it does not say which antennas are in use") from None
        self.connected = True
        loop = asyncio.get_running_loop()
        read = loop.time()
        while True:
            await asyncio.sleep(PING)
            if loop.time() - read >= READ_AGAIN:
                await self._read_lists()
                read = loop.time()
            else:
                await self._ask("ping")

    async def _read_ports(self) -> None:
        """For a switch that only tells of changes."""

    async def _read_lists(self) -> None:
        bands: dict[int, Band] = {}
        for text in await self._ask("band list", many=True):
            words, said = text.split(), fields(text)
            if len(words) < 2 or words[0] != "band" or not words[1].isdecimal():
                continue
            try:  # MHz
                start, stop = (round(float(said[k]) * 1e6) for k in ("freq_start", "freq_stop"))
            except (KeyError, OverflowError, ValueError):
                continue
            if 0 < start <= stop:  # without a range it is not in use
                number = int(words[1])
                bands[number] = Band(said.get("name", "").replace("_", " ").strip()[:40] or f"band {number}", start, stop)
        antennas, receives = {}, {}
        for text in await self._ask("antenna list", many=True):
            words = text.split()
            if len(words) > 1 and words[0] == "antenna" and words[1].isdecimal():
                number = int(words[1])
                antennas[number] = fields(text).get("name", "").replace("_", " ").strip()[:40] or f"Antenna {number}"
                with contextlib.suppress(ValueError):
                    receives[number] = int(fields(text).get("rx", "0"), 16)
        if not antennas or not bands:
            raise PluginError("it gives no " + ("bands" if antennas else "antennas"))
        self.bands, self.antennas, self.receives = dict(sorted(bands.items())), dict(sorted(antennas.items())), receives

    async def _receive(self, reader: asyncio.StreamReader) -> None:
        while line := await reader.readline():
            text = line.decode("ascii", "replace").strip()
            if text.startswith("R"):
                self._answer(text)
            elif text.startswith("S"):
                self._status(text.partition("|")[2])
        raise PluginError("it closed the connection")

    def _status(self, text: str) -> None:
        words = text.split()
        if len(words) < 2 or words[0] != "port" or words[1] not in ("1", "2"):
            return
        said = fields(text)
        if not said.get("rxant", "").isdecimal():
            return
        self.selected[int(words[1])] = int(said["rxant"])
        self._manual[int(words[1])] = said.get("source") == "MANUAL"
        if int(words[1]) == self.port:
            self.note = self._says(said)
        self._told.set()

    def _says(self, said: dict[str, str]) -> str:
        """What the operator must know of this radio's port, per kind of switch."""
        return ""

    async def _manual_first(self) -> None:
        """PiSCU-LAN chooses, not the switch. Only when needed: the switch keeps it in its memory."""
        if not self._manual.get(self.port):
            await self._ask(f"port set {self.port} source=MANUAL")

    async def _taken(self, antenna: int) -> None:
        """Waits until the switch says that the port has the antenna."""
        try:
            async with asyncio.timeout(ANSWER_TIMEOUT):
                while self.selected.get(self.port) != antenna:
                    self._told.clear()
                    await self._told.wait()
        except TimeoutError:
            raise PluginError("the antenna switch did not take the antenna") from None

    # -------------------------------------------------------------- commands

    def _answer(self, text: str) -> None:
        seq, _, rest = text[1:].partition("|")
        code, _, payload = rest.partition("|")
        code, payload = code.strip(), payload.strip()
        if self._waiting is None or self._waiting[0] != seq:
            return  # too late
        _, many, lines, answered = self._waiting
        if payload:
            lines.append(payload)
        if not answered.done() and (not many or not payload or not is_zero(code)):
            answered.set_result(code)

    async def _command(self, command: str, many: bool = False) -> tuple[str, list[str]]:
        """Sends a command; gives the code and the text of its answer. ``many``: a list, which ends with an empty line.
        What is sent does not go into an error or the log: it can be the password."""
        async with self._one:
            if self._writer is None:
                raise PluginError("there is no connection with the antenna switch")
            self._seq = self._seq % 255 + 1
            lines: list[str] = []
            answered = asyncio.get_running_loop().create_future()
            self._waiting = (str(self._seq), many, lines, answered)
            try:
                self._writer.write(f"C{self._seq}|{command}\r\n".encode("ascii"))
                return await asyncio.wait_for(answered, ANSWER_TIMEOUT), lines
            except TimeoutError:
                raise PluginError("the antenna switch does not answer") from None
            finally:
                self._waiting = None

    async def _ask(self, command: str, many: bool = False) -> list[str]:
        code, lines = await self._command(command, many)
        if not is_zero(code):
            raise PluginError(self.refused(code))
        return lines

    def refused(self, code: str) -> str:
        """Why the switch said no."""
        return f"the antenna switch refused it (code {code[:10]})"
