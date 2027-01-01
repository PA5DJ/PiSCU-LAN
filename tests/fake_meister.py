"""An Antenna Meister that is not there: the part of its firmware 2.4 (handleTcpCommand) that PiSCU-LAN uses, with its habits."""

import asyncio


class FakeMeister:
    def __init__(self, password="", antennas=8):
        self.password = password
        self.names = {n: f"Antenna_{n}" for n in range(1, antennas + 1)} | {1: "Dipole_80/40", 2: "Beam"}
        self.selected = {1: 1, 2: 3}
        self.auto = {1: True, 2: True}
        self.locked = {1: False, 2: False}  # PTT of the port is blocked
        self.ptt = {1: False, 2: False}
        self.greeting = "V0.7 AM"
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

    def status(self):
        for port in (1, 2):
            for w in self.writers:
                w.write(f"S0|port {port} auto={int(self.auto[port])} source={'AUTO' if self.auto[port] else 'MANUAL'} band=0 rxant={self.selected[port]}"
                        f" txant=0 tx=0 inhibit={int(self.locked[port])} failsafe=0 state=oob\r\n".encode())  # fmt: skip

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
                elif command == "antenna list":
                    for n, name in self.names.items():
                        answer(0, f"antenna {n} name={name} tx=00000000 rx=00000000")
                    answer(0)
                elif command == "sub port all":
                    answer(0)
                    self.status()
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
