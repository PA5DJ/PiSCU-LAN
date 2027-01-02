"""A GS-232 interface that is not there. It does what PathFinder's firmware 1.4 does: counts on to 450 without going round, waits before it
starts and after a stop, and takes the same key again, or a target the other way, for a stop."""

import threading
import time


class FakeRotor:
    def __init__(self, az=100.0, el=0.0, b=True, wide=False, speed=200.0, pause=0.05):
        self.az, self.el, self.b, self.top, self.speed, self.pause = az, el, b, 450 if wide else 359, speed, pause
        self.wrote: list[str] = []
        self.out = b""
        self.way, self.target, self.up, self.up_to = 0, None, 0, None  # way: +1 = clockwise
        self.wait = 0.0  # it starts no sooner
        self.silent = self.stuck = self.gone = self.closed = self.no_stop = False
        self._lock, self._then = threading.Lock(), time.monotonic()

    def _pass(self):
        now = time.monotonic()
        begin = max(self._then, self.wait)
        step, self._then = max(0.0, now - begin) * self.speed * (not self.stuck), now
        for name, way, to, top in (("az", self.way, self.target, self.top), ("el", self.up, self.up_to, 180)):
            at = min(top, max(0, getattr(self, name) + way * step))
            if to is not None and way and (at - to) * way >= 0:
                at, to = to, None
                if name == "az":
                    self.way, self.target = 0, None
                else:
                    self.up, self.up_to = 0, None
            setattr(self, name, at)

    @property
    def turning(self):
        with self._lock:
            self._pass()
            return self.way

    def _do(self, c):
        later = time.monotonic() + self.pause
        if c in ("C", "C2"):
            az, el = int(self.az), int(self.el)
            self._say((f"AZ={az:03d}" + (f" EL={el:03d}" if c == "C2" else "")) if self.b else f"+0{az:03d}" + (f"+0{el:03d}" if c == "C2" else ""))
        elif c == "S":
            if self.way or self.up:
                self.wait = later
            self.way = self.up = 0
            self.target = self.up_to = None
        elif c in "LR":
            way = 1 if c == "R" else -1
            moving, self.target = self.way and time.monotonic() >= self.wait, None
            self.way, self.wait = (0 if moving and way == self.way else way), later
        elif c in "UD":
            self.up, self.up_to, self.wait = (1 if c == "U" else -1), None, later
        elif c[0] in "MW":
            az, _, el = c[1:].partition(" ")
            if int(az) > self.top:
                return self._say(f">>ERROR<< AZ RANGE 0-{self.top}")
            way = (int(az) > self.az) - (int(az) < self.az)
            if self.way and way != self.way and time.monotonic() >= self.wait:
                self.way, self.target = 0, None
            else:
                self.way, self.target = way, int(az)
            if el:
                self.up, self.up_to = (int(el) > self.el) - (int(el) < self.el), int(el)
            self.wait = later
        else:
            self._say("?>")

    def _say(self, text):
        self.out += text.encode() + b"\r\n"

    # What pyserial has.

    @property
    def in_waiting(self):
        return len(self.out)

    def read(self, size=1):
        if self.gone:
            raise OSError("gone")
        if not self.out:
            time.sleep(0.005)
        with self._lock:
            said, self.out = self.out[:size], self.out[size:]
        return said

    def write(self, data):
        if self.gone or self.no_stop and data == b"S\r":
            raise OSError("gone")
        with self._lock:
            self._pass()
            for c in data.decode().split("\r")[:-1]:
                if c not in ("C", "C2"):
                    self.wrote.append(c)
                if not self.silent or c not in ("C", "C2"):
                    self._do(c)

    def close(self):
        self.closed = True
