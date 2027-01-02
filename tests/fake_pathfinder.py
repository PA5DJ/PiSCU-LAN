"""PathFinder's server, as its Linux program is (LINUX/src/pathfinder_server.c), with the rotator of fake_rotor.py behind it."""

import asyncio


class FakePathFinder:
    def __init__(self, rotor, password="secret", home="JO22LO49", elevation=False, every=0.02):
        self.rotor, self.password, self.home, self.elevation, self.every = rotor, password, home, elevation, every
        self.heard: list[str] = []
        self.dead = self.full = False  # dead: the interface does not answer, and the server says 0
        self.port = 0
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self):
        self._server = await asyncio.start_server(self._client, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    def drop(self):
        for writer in self._writers:
            writer.close()

    async def stop(self):
        self._server.close()
        self.drop()

    def _where(self):
        with self.rotor._lock:
            self.rotor._pass()
        az, el = (0, 0) if self.dead else (int(self.rotor.az), int(self.rotor.el))
        return f"AZ={az:.1f} EL={el:.1f}" if self.elevation else f"AZ={az:.1f}"

    async def _client(self, reader, writer):
        async def say(text):
            writer.write(text.encode() + b"\r\n")
            await writer.drain()

        async def push():
            while True:
                await asyncio.sleep(self.every)
                await say(self._where())

        self._writers.add(writer)
        pushing = None
        try:
            if self.full:
                return await say("SERVER_FULL")
            if self.password:
                await say("AUTH_REQUIRED")
                if (await reader.readline()).decode().strip() != f"AUTH {self.password}":
                    return await say("AUTH_FAIL")
                await say("AUTH_OK")
            await say(f"MODE=AZ{'+EL' if self.elevation else ''} HOME={self.home}")
            pushing = asyncio.create_task(push())
            while line := (await reader.readline()).decode().strip():
                self.heard.append(line)
                self._do(line)
        except OSError:
            pass
        finally:
            if pushing:
                pushing.cancel()
            self._writers.discard(writer)
            writer.close()

    def _do(self, line):
        word, _, value = line.partition(" ")
        r = self.rotor
        if word == "GOTO":
            # A GS-232B gets the elevation there is now with it, and below the azimuth: the one undoes the other.
            r.write(f"W{int(float(value)):03d} {int(r.el):03d}\r".encode())
        elif word == "GOTO_EL" and self.elevation:
            r.write(f"W{int(r.az):03d} {int(float(value)):03d}\r".encode())
        elif word in ("STOP", "CW", "CCW", "UP", "DOWN"):
            r.write({"STOP": b"S\r", "CW": b"R\r", "CCW": b"L\r", "UP": b"U\r", "DOWN": b"D\r"}[word])
