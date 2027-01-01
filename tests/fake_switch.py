"""Antenna switches that are not there. FakeMeister does what firmware 2.4 of the Meister does (handleTcpCommand), with its habits;
FakeGenius is made from the documentation and from what Station Manager sends."""

import asyncio


#: Number, name, MHz. 0 is "no band" in both.
BANDS = ((0, "None", 0, 0), (1, "160m", 1.8, 2.0), (2, "80m", 3.5, 3.8), (4, "40m", 7.0, 7.2), (6, "20_m", 14.0, 14.35), (8, "15m", 21.0, 21.45))


class FakeMeister:
    def __init__(self, password="", antennas=8):
        self.password = password
        self.names = {n: f"Antenna_{n}" for n in range(1, antennas + 1)} | {1: "Dipole_80/40", 2: "Beam"}
        #: Antenna: the bands that are ticked. 20 m is on 2 and 4, 15 m on none.
        self.rx = {1: 1 << 2 | 1 << 4, 2: 1 << 6, 3: 1 << 1, 4: 1 << 6 | 1 << 1}
        self.selected = {1: 1, 2: 3}
        self.auto = {1: True, 2: True}
        self.locked = {1: False, 2: False}  # PTT of the port is blocked
        self.ptt = {1: False, 2: False}
        self.greeting = "V0.7 AM"
        self.tells_first = True  # how the ports are, after "sub port all"
        self.mute = False  # takes commands, answers nothing
        self.commands = []
        self.writers = set()

    async def start(self, port=0):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", port)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    def drop(self):
        for w in list(self.writers):
            w.close()

    async def stop(self):
        self.server.close()
        self.drop()

    def says(self, port):
        return (f"port {port} auto={int(self.auto[port])} source={'AUTO' if self.auto[port] else 'MANUAL'} band=0 rxant={self.selected[port]}"
                f" txant=0 tx=0 inhibit={int(self.locked[port])} failsafe=0 state=oob")  # fmt: skip

    def status(self):
        for port in (1, 2):
            for w in self.writers:
                w.write(f"S0|{self.says(port)}\r\n".encode())

    async def _client(self, reader, writer):
        if len(self.writers) >= 4:
            return writer.close()
        self.writers.add(writer)
        known = not self.password
        writer.write(self.greeting.encode() + b"\r\n")
        try:
            while line := (await reader.readline()).decode().strip():
                head, _, command = line.partition("|")
                seq = head[1:]
                self.commands.append(command)
                if self.mute:
                    continue

                def answer(code, text=""):
                    writer.write(f"R{seq}|{code}|{text}\r\n".encode())  # noqa: B023

                if command.startswith("auth code="):
                    known = not self.password or command[10:] == self.password
                    answer(0 if known else 1, "" if known else "auth failed")
                elif not known:
                    answer(1, "not authenticated")
                if not known:
                    break
                if command == "ping":
                    answer(0)
                elif command == "band list":
                    for n, name, start, stop in BANDS:
                        answer(0, f"band {n} name={name} freq_start={start:.6f} freq_stop={stop:.6f} output=0")
                    answer(0)
                elif command == "antenna list":
                    for n, name in self.names.items():
                        answer(0, f"antenna {n} name={name} tx=00000000 rx={self.rx.get(n, 0):08X}")
                    answer(0)
                elif command == "sub port all":
                    answer(0)
                    if self.tells_first:
                        self.status()
                elif command.startswith("port get ") and not self.tells_first:
                    answer(0, self.says(int(command[9:])))
                elif command.startswith("port set "):
                    _, _, port, what = command.split(" ", 3)
                    self._set(int(port), what, answer)
        except ConnectionError:
            pass
        finally:
            self.writers.discard(writer)
            writer.close()

    def _set(self, port, what, answer):
        if "source=" in what:  # and nothing else in the line is looked at
            self.auto[port] = what.partition("source=")[2].strip() == "AUTO"
            answer(0)
            return self.status()
        antenna = int(what.partition("rxant=")[2].split()[0])
        if antenna and self.selected[3 - port] == antenna:
            self.locked[port] = True
            self.status()
            return answer(20)
        if self.ptt[port]:
            return answer(21, f"PTT active on port {port}")
        if self.selected[port] != antenna:
            self.selected[port], self.locked[port] = antenna, False
            self.status()
        answer(0)
        self.status()


class FakeGenius(FakeMeister):
    def __init__(self, **how):
        super().__init__(**how)
        self.greeting, self.tells_first = "V4.1.16 AG", False

    def _set(self, port, what, answer):
        if "source=" in what:
            self.auto[port] = False
        else:
            self.selected[port] = int(what.partition("rxant=")[2].split()[0])
        answer(0)
        asyncio.get_running_loop().call_later(0.05, self.status)
