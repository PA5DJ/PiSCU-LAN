"""Log files of what PiSCU-LAN does, for the page Logs: one per subject, kept over a restart.

A file that is full becomes the older one of two, so together they never take more than a few MB. Lines are written a few
seconds later, and together: that spares the SD card, and nothing waits for it.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from ..quietlog import NoRepeats

#: The files, and the parts of the program whose lines go in them; the last one takes the rest.
FILES = {
    "uploads": ("piscu_lan.web.upload",),
    "digi": ("piscu_lan.web.digi", "piscu_lan.web.pskreporter", "piscu_lan.web.waterfall"),
    "logbook": ("piscu_lan.web.logbook",),
    "network": ("piscu_lan.network", "piscu_lan.hotspot", "piscu_lan.bluetooth", "piscu_lan.web.tls"),
    "radio": (),
}
#: The size at which a file becomes the older one (bytes).
FULL = 500_000
#: Seconds until what was logged is written.
LATER = 5
#: Lines for the page at most.
SHOWN = 500
LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ([A-Z]+) (.*)")


class LogFiles(logging.Handler):
    def __init__(self, folder: Path) -> None:
        super().__init__(logging.INFO)
        self._folder = folder
        self._lines: list[tuple[str, str]] = []
        self._writing = threading.Lock()
        self._timer: threading.Timer | None = None
        self.addFilter(NoRepeats())
        self.addFilter(lambda record: "setup code" not in record.getMessage())  # it opens the wizard
        self.setFormatter(form := logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        form.converter = time.gmtime

    def emit(self, record: logging.LogRecord) -> None:
        name = next((n for n, parts in FILES.items() if record.name in parts), "radio")
        # More lines, as with a traceback, stay one entry.
        self._lines.append((name, self.format(record).replace("\r", "").replace("\n", "\n  ")))
        if self._timer is None:
            self._timer = threading.Timer(LATER, self.write)
            self._timer.daemon = True
            self._timer.start()

    def write(self) -> None:
        """Puts what waits in the files."""
        with self._writing:
            with self.lock:
                lines, self._lines, timer, self._timer = self._lines, [], self._timer, None
            if timer is not None:
                timer.cancel()
            try:
                for name in dict.fromkeys(n for n, _ in lines):
                    self._folder.mkdir(exist_ok=True)
                    file = self._folder / f"{name}.log"
                    with file.open("a", encoding="utf-8", newline="\n") as f:
                        f.writelines(f"{text}\n" for n, text in lines if n == name)
                    if file.stat().st_size > FULL:
                        file.replace(self._folder / f"{name}.old.log")
            except OSError:  # a full card must not stop anything; it is in the system's log too
                pass

    def close(self) -> None:
        self.write()
        super().close()

    def clear(self) -> None:
        with self._writing:
            with self.lock:
                self._lines = []
            for name in FILES:
                for file in (f"{name}.log", f"{name}.old.log"):
                    (self._folder / file).unlink(missing_ok=True)

    def _entries(self, name: str) -> Iterator[dict[str, str]]:
        entry = None
        for file in (f"{name}.old.log", f"{name}.log"):
            try:
                text = (self._folder / file).read_text("utf-8", "replace")
            except OSError:
                continue
            for line in text.splitlines():
                if found := LINE.match(line):
                    if entry:
                        yield entry
                    entry = {"at": found[1], "level": found[2], "log": name, "text": found[3]}
                elif entry:
                    entry["text"] += f"\n{line}"
        if entry:
            yield entry

    def read(self, name: object = "", text: object = "", problems: object = False, everything: object = False) -> dict:
        """The entries of one file, or of all, newest first: {"count", "lines"}."""
        self.write()
        looked = str(text or "").casefold()
        with self._writing:
            found = [e for n in ([name] if name in FILES else FILES) for e in self._entries(n)
                     if (not problems or e["level"] != "INFO") and looked in e["text"].casefold()]  # fmt: skip
        found.sort(key=lambda e: e["at"])
        found.reverse()
        return {"count": len(found), "lines": found if everything else found[:SHOWN]}
