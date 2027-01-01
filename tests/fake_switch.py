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
        self.tx = dict(self.rx)
        self.bands = {n: [name, round(start * 1e6), round(stop * 1e6), 0] for n, name, start, stop in BANDS}
        self.bands |= {n: ["", 0, 0, 0] for n in range(1, 32) if n not in self.bands}
        self.name = "Shack_switch"
        self.failsafe = dict(enabled=0, busy=0, oob=0, noant=0, primary=0, secondary=0)
        self.stack = ["0", ""]
        self.hz = {1: 0, 2: 0}
        self.on_failsafe = {1: 0, 2: 0}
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
        band, spare = self.band(port), self.on_failsafe[port]
        state = self.state(port)
        return (f"port {port} auto={int(self.auto[port])} source={'AUTO' if self.auto[port] else 'MANUAL'} band={band} rxant={spare or self.selected[port]}"
                f" txant=0 tx=0 inhibit={int(self.locked[port])} failsafe={int(bool(spare))} state={'failsafe_' * bool(spare)}{state}")  # fmt: skip

    def band(self, port):
        return next((n for n, (_, start, stop, _) in sorted(self.bands.items()) if start and start <= self.hz[port] <= stop), 0)

    def wants(self, port):
        return next((a for a in self.names if self.tx.get(a, 0) >> self.band(port) & 1), 0)

    def state(self, port):
        if not self.band(port):
            return "oob"
        want = self.wants(port) if self.auto[port] else self.selected[port]
        if not want:
            return "noant"
        return "ok" if self.selected[port] == want else "busy"

    def evaluate(self, port):
        """handleAutoFreq and the failsafe, as far as it matters here."""
        if not self.auto[port]:
            return
        want, other = self.wants(port), 3 - port
        if self.band(port) and want != (self.on_failsafe[other] or self.selected[other]):
            self.selected[port] = want
        elif self.band(port) and want:
            self.selected[port] = 0
        fs, state = self.failsafe, self.state(port)
        self.on_failsafe[port] = fs["primary"] if fs["enabled"] and fs.get(state) else 0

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
                    for n, (name, start, stop, output) in sorted(self.bands.items()):
                        answer(0, f"band {n} name={name} freq_start={start / 1e6:.6f} freq_stop={stop / 1e6:.6f}{self.output(output)}")
                    answer(0)
                elif command == "antenna list":
                    for n, name in self.names.items():
                        answer(0, self.antenna(n, name))
                    answer(0)
                elif command == "info get":
                    answer(0, f" serial=1234 name={self.name} ports=2 antennas={len(self.names)}")
                elif command == "stack list":
                    answer(0, "stack serial=AM-77 name=Second_one antennas=8 ports=2")
                    answer(0)
                elif command == "stack get":
                    answer(0, f"stack in_use={self.stack[0]} serial={self.stack[1]} mode=0")
                elif command == "conf get":
                    answer(0, self.conf())
                    self.status()
                elif command == "port swap":
                    if any(self.ptt.values()):
                        answer(21, "PTT active")
                        continue
                    self.selected = {1: self.selected[2], 2: self.selected[1]}
                    self.auto, self.on_failsafe = {1: False, 2: False}, {1: 0, 2: 0}
                    self.status()
                    answer(0)
                elif command.startswith(("conf set ", "band set ", "antenna set ", "stack set ")):
                    self.write(command)
                    answer(0)
                    self.status()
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

    def output(self, output):
        return f" output={output}"

    def antenna(self, n, name):
        return f"antenna {n} name={name} tx={self.tx.get(n, 0):08X} rx={self.rx.get(n, 0):08X}"

    def conf(self):
        return f"conf name={self.name} " + " ".join(f"failsafe_{k}={v}" for k, v in self.failsafe.items())

    def write(self, command):
        what, _, rest = command.split(" ", 2)
        said = dict(w.split("=", 1) for w in rest.split() if "=" in w)
        if what == "conf" and "name" in said:
            self.name = rest.partition("name=")[2]
        elif what == "conf":
            self.failsafe |= {k.removeprefix("failsafe_"): int(v) for k, v in said.items()}
        elif what == "stack":
            self.stack = [said["in_use"], said["serial"] or self.stack[1]]
            self.names |= {n: f"Slave_{n - 8}" for n in range(9, 17)} if said["in_use"] == "1" else {}
        elif what == "band":
            self.bands[int(rest.split()[0])] = [said["name"], round(float(said["freq_start"]) * 1e6), round(float(said["freq_stop"]) * 1e6),
                                                int(said.get("output", 0))]  # fmt: skip
        else:
            n = int(rest.split()[0])
            self.names[n], self.rx[n], self.tx[n] = said["name"], int(said["rx"], 16), int(said["tx"], 16)

    def _set(self, port, what, answer):
        if "source=" in what:  # and nothing else in the line is looked at
            self.auto[port] = what.partition("source=")[2].strip() == "AUTO"
            answer(0)
            if self.hz[port]:
                self.evaluate(port)
            self.on_failsafe[port] *= self.auto[port]
            return self.status()
        if "freq=" in what:
            before = self.band(port)
            self.hz[port] = int(what.partition("freq=")[2])
            if self.auto[port] and self.band(port) != before or not self.band(port):
                self.evaluate(port)
                self.status()
            return answer(0)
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
        self.inband, self.bandcheck = 0, 1

    def output(self, output):
        return ""

    def antenna(self, n, name):
        return f"antenna {n} name={name} tx={self.tx.get(n, 0):04X} rx={self.rx.get(n, 0):04X} inband=0001 hotkey={n}"

    def conf(self):
        return f"conf name={self.name} inband_port={self.inband} bandcheck={self.bandcheck}"

    def write(self, command):
        if "inband_port" in command:
            self.inband = int(command[-1])
        elif "bandcheck" in command:
            self.bandcheck = int(command[-1])
        else:
            super().write(command)

    def _set(self, port, what, answer):
        if "source=" in what:
            self.auto[port] = False
        else:
            self.selected[port] = int(what.partition("rxant=")[2].split()[0])
        answer(0)
        asyncio.get_running_loop().call_later(0.05, self.status)
