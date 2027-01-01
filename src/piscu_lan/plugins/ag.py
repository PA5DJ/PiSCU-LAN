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
from collections.abc import Callable
from dataclasses import dataclass

from .base import PORTS, Band, Change, Plugin, PluginError, Settings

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
#: And this long after a change of the settings in it: a slave takes a moment (s).
READ_SOON = 2.0
#: What a name may have on the wire, where a space is "_".
NAME = re.compile(r"[!-<>-{}~]+")
#: The highest frequency that fits in the switch (Hz).
HIGHEST = 4_290_000_000


def fields(text: str) -> dict[str, str]:
    return dict(word.split("=", 1) for word in text.split() if "=" in word)


def wire(name: object, most: int, what: str) -> str:
    """A name as the switch wants it."""
    text = str(name or "").strip().replace(" ", "_")
    if not NAME.fullmatch(text) or len(text) > most:
        raise PluginError(f"{what}: give a name of 1 to {most} ordinary letters, digits and signs, without = and |")
    return text


def whole(value: object, most: int, what: str) -> int:
    if type(value) is not int or not 0 <= value <= most:
        raise PluginError(f"{what}: choose 0 to {most}")
    return value


def yes(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise PluginError(f"{what}: say on or off")
    return value


def mhz(hz: int) -> str:
    return f"{hz / 1e6:.3f} MHz" if hz % 1000 == 0 else f"{hz / 1e6:.6f} MHz"


@dataclass(frozen=True, slots=True)
class Said:
    """What the switch last told of a port."""

    auto: bool
    state: str
    blocked: bool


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
    #: The bands that can be changed, and the longest names.
    last_band = 31
    band_name = 15
    antenna_name = 31
    #: The columns of bands that an antenna has, and how wide they are.
    masks: tuple[tuple[str, str], ...] = (("rx", "RX"), ("tx", "TX"))
    mask_digits = 4

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self._writer: asyncio.StreamWriter | None = None
        self._seq = 0
        self._one = asyncio.Lock()  # one command at a time: during a list the Meister drops others
        self._waiting: tuple[str, bool, list[str], asyncio.Future] | None = None
        self._told = asyncio.Event()  # a port status came in
        self._read_next = 0.0  # when to read the lists again
        self.said: dict[int, Said] = {}
        #: As the switch has them, also what is not in use. For the settings.
        self.band_rows: dict[int, dict] = {}
        self.antenna_rows: dict[int, dict] = {}

    def take(self, settings: Settings) -> None:
        super().take(settings)
        self._begin()

    def _begin(self) -> None:
        """Forget what the switch was told: a new connection, or another port."""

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
            self.selected, self.said = {}, {}
            self._begin()
            self.log.add("info", f"Connected to {s.host}:{s.tcp}")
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
        for text in await self._ask("info get"):
            said = fields(text)
            self.info = {"name": said.get("name", "").replace("_", " ")[:40], "serial": said.get("serial", "")[:40], "version": said.get("v", "")[:20]}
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
        self._read_next = loop.time() + READ_AGAIN
        while True:
            await asyncio.sleep(PING)
            if loop.time() >= self._read_next:
                self._read_next = loop.time() + READ_AGAIN
                await self._read_lists()
            else:
                await self._ask("ping")

    async def _read_ports(self) -> None:
        """For a switch that only tells of changes."""

    async def _read_lists(self) -> None:
        bands: dict[int, dict] = {}
        for text in await self._ask("band list", many=True):
            words, said = text.split(), fields(text)
            if len(words) < 2 or words[0] != "band" or not words[1].isdecimal():
                continue
            try:  # MHz
                start, stop = (round(float(said[k]) * 1e6) for k in ("freq_start", "freq_stop"))
            except (KeyError, OverflowError, ValueError):
                continue
            bands[int(words[1])] = {"name": said.get("name", "").replace("_", " ").strip()[:40], "start": start, "stop": stop,
                                    "output": int(said["output"]) if said.get("output", "").isdecimal() else 0}  # fmt: skip
        antennas: dict[int, dict] = {}
        for text in await self._ask("antenna list", many=True):
            words, said = text.split(), fields(text)
            if len(words) > 1 and words[0] == "antenna" and words[1].isdecimal():
                number = int(words[1])
                row = {"name": said.get("name", "").replace("_", " ").strip()[:40] or f"Antenna {number}",
                       "hotkey": said["hotkey"] if said.get("hotkey", "").isdecimal() else "0"}  # fmt: skip
                for mask, _ in self.masks:
                    try:
                        row[mask] = int(said.get(mask, "0"), 16)
                    except ValueError:
                        row[mask] = 0
                antennas[number] = row
        # Without a range a band is not in use.
        used = {n: Band(b["name"] or f"band {n}", b["start"], b["stop"]) for n, b in sorted(bands.items()) if 0 < b["start"] <= b["stop"]}
        if not antennas or not used:
            raise PluginError("it gives no " + ("bands" if antennas else "antennas"))
        if (used, antennas) != (self.bands, self.antenna_rows):
            self._begin()  # other bands or antennas: what was right may not be now
        self.band_rows, self.antenna_rows, self.bands = dict(sorted(bands.items())), dict(sorted(antennas.items())), used
        self.antennas = {n: row["name"] for n, row in self.antenna_rows.items()}

    async def _receive(self, reader: asyncio.StreamReader) -> None:
        while line := await reader.readline():
            text = line.decode("ascii", "replace").strip()
            if text.startswith("S"):
                self.log.add("rx", text)
            if text.startswith("R"):
                self._answer(text)
            elif text.startswith("S"):
                self._status(text.partition("|")[2])
        raise PluginError("it closed the connection")

    def _status(self, text: str) -> None:
        words = text.split()
        if words[:2] == ["antenna", "reload"]:
            self._read_next = 0
        if len(words) < 2 or words[0] != "port" or words[1] not in ("1", "2"):
            return
        said = fields(text)
        if not said.get("rxant", "").isdecimal():
            return
        port = int(words[1])
        self.selected[port] = int(said["rxant"])
        self.said[port] = Said(said.get("source") == "AUTO", said.get("state", "").lower(), said.get("inhibit") == "1")
        self._told.set()

    async def _until(self, test: Callable[[], bool], why: str) -> None:
        """Waits until the switch says that it did what was asked."""
        try:
            async with asyncio.timeout(ANSWER_TIMEOUT):
                while not test():
                    self._told.clear()
                    await self._told.wait()
        except TimeoutError:
            raise PluginError(why) from None

    def _free(self, antenna: int) -> None:
        if antenna and antenna not in self.antennas:
            raise PluginError("there is no such antenna")
        if antenna and self.selected.get(3 - self.port) == antenna:  # not even asked: the Meister would block PTT
            raise PluginError(f"{self.antennas[antenna]} is in use on port {PORTS[3 - self.port]}")

    async def _taken(self, antenna: int) -> None:
        await self._until(lambda: self.selected.get(self.port) == antenna, "the antenna switch did not take the antenna")

    # -------------------------------------------------------------- settings

    async def config(self) -> dict:
        await self._read_lists()
        conf = fields(" ".join(await self._ask("conf get")))
        return {"bands": [{"n": n} | row for n, row in self.band_rows.items() if 0 < n <= self.last_band],
                "antennas": [{"n": n} | row for n, row in self.antenna_rows.items()],
                "masks": self.masks, "conf": conf}  # fmt: skip

    async def send(self, change: Change) -> None:
        await self._ask(change.command)

    def changes(self, part: str, now: dict, values: object) -> list[Change]:
        make = {"bands": self._band_changes, "antennas": self._antenna_changes}.get(part)
        if make is None or part not in self.parts:
            raise PluginError("there is no such setting")
        if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
            raise PluginError("that is no list")
        rows = {row["n"]: row for row in now[part]}
        return [change for v in values if (change := make(self._row(rows, v), v))]

    @staticmethod
    def _row(rows: dict[int, dict], value: dict) -> dict:
        number = value.get("n")
        if type(number) is not int or number not in rows:
            raise PluginError("the switch has other rows now: open the page again")
        return rows[number]

    def _band_changes(self, row: dict, value: dict) -> Change | None:
        n = row["n"]
        ends = []
        for k in ("start", "stop"):  # Hz
            if type(value.get(k)) is not int or not 0 <= value[k] <= HIGHEST:
                raise PluginError(f"band {n}: fill in the start and the end in MHz, up to {HIGHEST / 1e6:.0f}")
            ends.append(value[k])
        start, stop = ends
        if ends != [0, 0] and not 0 < start <= stop:
            raise PluginError(f"band {n}: the end comes after the start; both 0 when it is not in use")
        new = {"start": start, "stop": stop} | self._band_more(value, n)
        if new.items() <= row.items() and str(value.get("name") or "").strip() == row["name"]:
            return None
        name = wire(value.get("name") or f"Band {n}", self.band_name, f"band {n}")
        more = "".join(f" {k}={v}" for k, v in new.items() if k not in ("start", "stop"))
        text = more.replace(" ", ", ").replace("=", " ")
        where = f"{mhz(start)} to {mhz(stop)}" if stop else "not in use"
        return Change(f"band set {n} name={name} freq_start={start / 1e6:.6f} freq_stop={stop / 1e6:.6f}{more}",
                      f"Band {n}: {name.replace('_', ' ')}, {where}{text}")  # fmt: skip

    def _band_more(self, value: dict, n: int) -> dict[str, int]:
        """What a band has besides its name and range."""
        return {}

    def _antenna_changes(self, row: dict, value: dict) -> Change | None:
        n = row["n"]
        new = {mask: whole(value.get(mask), 16**self.mask_digits - 1, f"antenna {n}") for mask, _ in self.masks}
        if new.items() <= row.items() and str(value.get("name") or "").strip() == row["name"]:
            return None
        name = wire(value.get("name") or f"Antenna {n}", self.antenna_name, f"antenna {n}")
        bands = [title + " " + (", ".join(b.name for m, b in self.bands.items() if new[mask] >> m & 1) or "none") for mask, title in self.masks]
        command = f"antenna set {n} name={name}" + "".join(f" {k}={v:0{self.mask_digits}X}" for k, v in new.items()) + self._antenna_more(row)
        return Change(command, f"Antenna {n}: {name.replace('_', ' ')}; {'; '.join(bands)}")

    def _antenna_more(self, row: dict) -> str:
        return ""

    def written(self, part: str) -> None:
        self._read_next = asyncio.get_running_loop().time() + READ_SOON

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
            if command != "ping":
                self.log.add("tx", f"C{self._seq}|" + ("auth code=***" if command.startswith("auth") else command))
            try:
                self._writer.write(f"C{self._seq}|{command}\r\n".encode("ascii"))
                code = await asyncio.wait_for(answered, ANSWER_TIMEOUT)
                if command != "ping":
                    self.log.add("rx", f"R{self._seq}|{code}|" + (f"{len(lines)} lines" if many else " ".join(lines)))
                return code, lines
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
