"""Trial: how well and how fast does a Pi decode FT8 and FT4? Compares jt9 (WSJT-X) with ft8_lib.

Only for a Pi 4 or later (also 400, 500 and Compute Module 4 or 5): smaller ones have too little to
spare. Runs on the Pi as a normal user, without sudo. Nothing is installed: everything goes into
~/piscu-ft8-test, and "remove" deletes that folder. It never touches the radio or the service.

    python3 ft8_test.py run      download (about 12 MB, the first time only), build and measure
    python3 ft8_test.py remove   delete ~/piscu-ft8-test
"""

from __future__ import annotations

import math
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import wave
from array import array
from pathlib import Path

HOME = Path.home() / "piscu-ft8-test"
MARKER = HOME / ".piscu-ft8-test"
FT8_LIB_COMMIT = "9fec6ca39886edbf96f4f5e71edc76da5074e871"
FT8_LIB_URL = f"https://codeload.github.com/kgoba/ft8_lib/tar.gz/{FT8_LIB_COMMIT}"
#: jt9 and the libraries of it that a Pi OS Lite lacks. Only unpacked, not installed.
PACKAGES = ["wsjtx", "libqt5core5t64", "libgfortran5", "libhamlib4t64"]
RECORDINGS = ["191111_110615", "20m_busy/test_05", "20m_busy/test_11"]
#: Between the end of a transmission and the next slot there are about 2 s.
TIME_LIMIT = 2.0
RATE = 12000
NOISE = 1000.0  # RMS, in 16-bit steps
#: Made signals: SNR in 2500 Hz, as WSJT-X counts it.
MADE_SNR = {
    "FT8": [0, -4, -8, -10, -12, -14, -16, -18, -19, -20, -21, -22],
    "FT4": [0, -3, -6, -8, -10, -11, -12, -13, -14, -15, -16, -17],
}
LINE = re.compile(r"^\d{4,6}\s+[-+.\d]+\s+[-+.\d]+\s+\d+\s+[~+]\s+(.*\S)")


def fast_enough(model: str) -> bool:
    """A Pi 4 or later: "Raspberry Pi 4 Model B", "Raspberry Pi 500", "Raspberry Pi Compute Module 5"."""
    match = re.match(r"Raspberry Pi (?:Compute Module )?(\d+)", model)
    return match is not None and int(match[1]) >= 4


def messages(output: str) -> set[str]:
    """The decoded texts, without WSJT-X's remarks at the end ("a1", "? a2")."""
    found = set()
    for line in output.splitlines():
        if match := LINE.match(line):
            text = re.sub(r"(\s+\?)?(\s+a\d+)?$", "", match[1])
            found.add(" ".join(re.sub(r"[<>]", "", text).split()))
    return found


def run(argv: list, **kwargs) -> str:
    result = subprocess.run([str(a) for a in argv], capture_output=True, text=True, errors="replace", timeout=120, **kwargs)
    if result.returncode:
        raise RuntimeError(f"{argv[0]} failed ({result.returncode}): {(result.stderr or result.stdout).strip()[-600:]}")
    return result.stdout


# ------------------------------------------------------------------ set up


def set_up() -> tuple[Path, Path, dict[str, str]]:
    if HOME.exists() and not MARKER.exists():
        sys.exit(f"{HOME} exists but is not from this test; not touching it.")
    HOME.mkdir(exist_ok=True)
    MARKER.touch()
    lib = HOME / f"ft8_lib-{FT8_LIB_COMMIT}"
    if not (lib / "decode_ft8").exists():
        print("Downloading and building ft8_lib ...", flush=True)
        archive = HOME / "ft8_lib.tar.gz"
        with urllib.request.urlopen(FT8_LIB_URL, timeout=60) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
        with tarfile.open(archive) as tar:
            tar.extractall(HOME, filter="data")
        run(["make", "-j3", "decode_ft8", "gen_ft8"], cwd=lib)
    root = HOME / "root"
    jt9 = root / "usr/bin/jt9"
    if not jt9.exists():
        print("Downloading jt9 (WSJT-X) from Debian ...", flush=True)
        debs = HOME / "debs"
        debs.mkdir(exist_ok=True)
        run(["apt-get", "download", *PACKAGES], cwd=debs)
        for deb in debs.glob("*.deb"):
            run(["dpkg-deb", "-x", deb, root])
    libs = next(root.glob("usr/lib/*-linux-gnu*"))
    env = {**os.environ, "LD_LIBRARY_PATH": str(libs), "LC_ALL": "C"}
    missing = [line.strip() for line in run(["ldd", jt9], env=env).splitlines() if "not found" in line]
    if missing:
        sys.exit("jt9 lacks libraries:\n  " + "\n  ".join(missing))
    return lib, jt9, env


# ------------------------------------------------------------- test signals


def amplitude(snr: float) -> float:
    """Of a sine that has this SNR (dB in 2500 Hz) in white noise of NOISE RMS at 12 kHz."""
    return NOISE * math.sqrt(2 * 2500 / (RATE / 2) * 10 ** (snr / 10))


def made_signals(lib: Path, mode: str, seed: int) -> tuple[Path, set[str]]:
    """One slot with twelve signals from strong to weak in noise: here the right answer is known."""
    rng = random.Random(seed)
    snrs = MADE_SNR[mode]
    order = rng.sample(range(len(snrs)), len(snrs))
    mix: list[float] = []
    texts = set()
    one = HOME / "one.wav"
    for place, index in enumerate(order):
        text = f"CQ K1T{chr(65 + index)}{chr(65 + seed)} FN{20 + index}"
        texts.add(text)
        run([lib / "gen_ft8", text, one, 400 + 210 * place, *(["-ft4"] if mode == "FT4" else [])])
        with wave.open(str(one)) as wav:
            samples = array("h", wav.readframes(wav.getnframes()))
        if not mix:
            mix = [rng.gauss(0, NOISE) for _ in samples]
        scale = amplitude(snrs[index]) / max(samples)
        for i, value in enumerate(samples):
            mix[i] += value * scale
    path = HOME / f"made_{mode}_{seed}.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(array("h", (max(-32768, min(32767, round(v))) for v in mix)).tobytes())
    return path, texts


# ----------------------------------------------------------------- measure


def service_wait() -> float | None:
    """Seconds that PiSCU-LAN's main thread has waited for a processor since it started."""
    pid = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", "piscu-lan"], capture_output=True, text=True).stdout.strip()
    try:
        return int(Path(f"/proc/{pid}/schedstat").read_text().split()[1]) / 1e9 if pid not in ("", "0") else None
    except (OSError, ValueError, IndexError):
        return None


def available_mb() -> int:
    return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) // 1024


def measure() -> None:
    try:
        model = Path("/proc/device-tree/model").read_text().strip("\0\n ")
    except OSError:
        model = "not a Raspberry Pi"
    if not fast_enough(model):
        sys.exit(f"FT8 and FT4 need a Raspberry Pi 4 or later. This is: {model}.")
    print(f"{model}")
    if available_mb() < 250:
        sys.exit("Less than 250 MB of memory free: stopping, so that PiSCU-LAN is not in danger.")
    lib, jt9, env = set_up()
    work = HOME / "work"
    work.mkdir(exist_ok=True)
    base = ["nice", "-n", "19"]

    def jt9_args(mode: str, depth: int) -> list:
        return [*base, jt9, "-8" if mode == "FT8" else "-5", "-d", depth, "-L", 200, "-H", 3000, "-a", work, "-t", work]

    decoders = {
        "ft8_lib": lambda mode: [*base, lib / "decode_ft8", *(["-ft4"] if mode == "FT4" else [])],
        "jt9 fast": lambda mode: jt9_args(mode, 1),
        "jt9 normal": lambda mode: jt9_args(mode, 2),
        "jt9 deep": lambda mode: jt9_args(mode, 3),
    }

    print("Making test signals ...", flush=True)
    tests = []
    for name in RECORDINGS:
        path = lib / "test/wav" / f"{name}.wav"
        tests.append(("FT8", f"recording {path.stem}", path, messages(path.with_suffix(".txt").read_text())))
    for mode in ("FT8", "FT4"):
        for seed in (1, 2):
            tests.append((mode, f"made signals {seed}", *made_signals(lib, mode, seed)))

    # One run first, not counted: loading from the SD card is slow only once.
    for command in decoders.values():
        run([*command("FT8"), tests[0][2]], cwd=work, env=env)
    time.sleep(1)

    def waited(seconds: float) -> float | None:
        before = service_wait()
        time.sleep(seconds)
        after = service_wait()
        return None if before is None or after is None else (after - before) / seconds * 1000

    idle = waited(5)
    print("\n'found' counts messages that are also in the reference; 'other' ones may be right or false.\n")
    print(f"{'mode':5}{'test':27}{'decoder':12}{'found':>8}{'other':>7}{'time':>9}")
    slowest: dict[tuple[str, str], float] = {}
    start, wait_start = time.monotonic(), service_wait()
    for mode, title, path, expected in tests:
        for name, command in decoders.items():
            begin = time.monotonic()
            found = messages(run([*command(mode), path], cwd=work, env=env))
            took = time.monotonic() - begin
            slowest[name, mode] = max(slowest.get((name, mode), 0), took)
            right = len(found & expected)
            print(f"{mode:5}{title:27}{name:12}{f'{right}/{len(expected)}':>8}{len(found) - right:>7}{took:>7.2f} s", flush=True)
    wait_end, busy = service_wait(), time.monotonic() - start

    print("\nSlowest decode, against about 2 s until the next slot:")
    for (name, mode), took in sorted(slowest.items(), key=lambda item: (item[0][1], item[0][0])):
        print(f"  {mode} {name:12}{took:6.2f} s  {'in time' if took < TIME_LIMIT else 'TOO SLOW'}")
    if idle is not None and wait_start is not None and wait_end is not None:
        print(f"\nPiSCU-LAN waited for a processor: {idle:.1f} ms per second at rest, "
              f"{(wait_end - wait_start) / busy * 1000:.1f} ms per second while decoding.")  # fmt: skip
    print(f"Memory free: {available_mb()} MB. Everything of this test is in {HOME}.")


def remove() -> None:
    if not HOME.exists():
        print("Nothing to remove.")
    elif not MARKER.exists():
        sys.exit(f"{HOME} is not from this test; not touching it.")
    else:
        shutil.rmtree(HOME)
        print(f"Removed {HOME}.")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["run"]:
            try:
                measure()
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                sys.exit(f"Stopped: {exc}")
        case ["remove"]:
            remove()
        case _:
            sys.exit(__doc__)
