"""An SPE Expert amplifier that is not there, made after SPE's guide. What the guide does not say is a guess, and is called so here."""

BANDS = {"13K": 12, "15K": 12, "20K": 11}
ANTENNAS = {"13K": 4, "15K": 4, "20K": 6}


class FakeSpe:
    def __init__(self, kind="13K"):
        self.kind, self.operate, self.sending, self.band, self.antenna, self.level, self.input = kind, False, False, 5, 1, "L", 1
        self.watts, self.warning, self.alarm, self.on = 0, "N", "N", True
        self.out, self._in, self.keys = b"", b"", []

    def text(self):
        two, send = self.kind == "20K", self.sending
        heats = "033,030,031" if two else "033,000,000"
        return (f",{self.kind},{'O' if self.operate else 'S'},{'T' if send else 'R'},{'x' if two else 'A'},{self.input},{self.band:02d},{self.antenna}a,0r,{self.level},"
                f"{self.watts if send else 0:04d},{1.2 if send else 0:5.2f},{1.35 if send else 0:5.2f},{48 if send else 0:4.1f},{21.5 if send else 0:4.1f},{heats},{self.warning},{self.alarm},")

    def write(self, data):
        self._in += data
        while (at := self._in.find(b"\x55\x55\x55\x01")) >= 0 and len(self._in) >= at + 6:
            code, check = self._in[at + 4], self._in[at + 5]
            self._in = self._in[at + 6:]
            if code == check and self.on:
                self._do(code)
        return len(data)

    def _do(self, code):
        if code == 0x90:
            body = self.text().encode()
            total = sum(body)
            self.out += b"\xaa\xaa\xaa" + bytes((len(body),)) + body + bytes((total % 256, total // 256)) + b"\r\n"
            return
        self.keys.append(code)
        self.out += bytes((0xAA, 0xAA, 0xAA, 1, code, code))
        if code == 0x0D:
            self.operate = not self.operate
        elif code == 0x0B:  # a guess: round, as with the key on the front
            self.level = {"L": "M", "M": "H", "H": "L"}[self.level]
        elif code == 0x04:
            self.antenna = self.antenna % ANTENNAS[self.kind] + 1
        elif code == 0x01:
            self.input = 3 - self.input
        elif code in (0x02, 0x03):
            self.band = (self.band + (1 if code == 3 else -1)) % BANDS[self.kind]
        elif code == 0x0A:
            self.on = self.operate = False

    @property
    def in_waiting(self):
        return len(self.out)

    def read(self, size=1):
        data, self.out = self.out[:size], self.out[size:]
        return data
