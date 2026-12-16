#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Can a Raspberry Pi 3 or 4 read the scope of an FTDX10 / FTDX101? An experiment.

The audio port (PCM/I2S) of these models can follow an outside clock. This
program lets the radio's scope clock drive it, records for a while and looks
for scope frames in the bits. Nothing is installed: the setting of the audio
port is gone after the test, or at the latest after a restart.

    sudo python3 pi34_scope_test.py              record and judge
    python3 pi34_scope_test.py --file scope.raw  judge an earlier recording

Wiring and what the results mean: see README.md next to this file.
"""

import argparse
import os
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

FRAME = 4096
FRAME_BITS = FRAME * 8
ROW = 850
TAIL_BITS = (FRAME - 3102) * 8  # every frame ends with this many zeros
NAME = "piscuscope"
RATE = 32000  # only a label: the radio sets the pace

# As Raspberry Pi's adau7002-simple overlay, but with the bit clock from
# outside and the frames counted by the Pi itself: 32 clocks, two 16-bit
# words, no gaps. The codec is only there because ALSA wants one.
OVERLAY = """/dts-v1/;
/plugin/;
/ {
    compatible = "brcm,bcm2835";
    fragment@0 {
        target = <&i2s>;
        __overlay__ { status = "okay"; };
    };
    fragment@1 {
        target-path = "/";
        __overlay__ {
            piscu_codec: piscu-scope-codec {
                #sound-dai-cells = <0>;
                compatible = "adi,adau7002";
                status = "okay";
            };
        };
    };
    fragment@2 {
        target = <&sound>;
        __overlay__ {
            compatible = "simple-audio-card";
            simple-audio-card,name = "%(name)s";
            simple-audio-card,format = "dsp_b";
            simple-audio-card,bitclock-master = <&piscu_outside>;
            simple-audio-card,frame-master = <&piscu_pi>;
            %(inversion)s
            simple-audio-card,widgets = "Microphone", "Microphone Jack";
            simple-audio-card,routing = "PDM_DAT", "Microphone Jack";
            status = "okay";
            piscu_pi: simple-audio-card,cpu { sound-dai = <&i2s>; };
            piscu_outside: simple-audio-card,codec { sound-dai = <&piscu_codec>; };
        };
    };
};
"""


def overlay_source(edge: str) -> str:
    """The radio's data is valid on the falling edge, which the driver calls inverted."""
    inversion = "simple-audio-card,bitclock-inversion;" if edge == "falling" else ""
    return OVERLAY % {"name": NAME, "inversion": inversion}


# ------------------------------------------------------------- finding frames


def to_bits(raw: bytes) -> str:
    """ALSA's little-endian 16-bit samples, as the string of bits that came in."""
    raw = raw[: len(raw) // 4 * 4]
    if not raw:
        return ""
    swapped = bytearray(raw)
    swapped[0::2], swapped[1::2] = raw[1::2], raw[0::2]
    return bin(int.from_bytes(b"\1" + swapped, "big"))[3:]


def radio_at(bits: str, p: int) -> str:
    """The radio whose frame can start at ``p``, or "": zeros before it, and bytes 1699-1701 as that radio sends them."""
    if p < 0 or "1" in bits[max(0, p - TAIL_BITS) : p]:
        return ""
    mark = bits[p + 1699 * 8 : p + 1702 * 8]
    if mark[:16] == "0" * 8 + "1" * 8:
        return "FTDX10"
    shifted_ftdx10 = mark[:8] == "0" * 8 and mark[16:20] == "1111"
    return "FTDX101" if mark[8:16] == "00000001" and not shifted_ftdx10 else ""


def hunt(bits: str, search: int) -> tuple[int | None, int]:
    """The first start of a frame after ``search``, and where to search on if this is none. (None, -1) at the end."""
    zeros = bits.find("0" * (TAIL_BITS - 250), search)
    one = bits.find("1", zeros) if zeros >= 0 else -1
    if one < 0:
        return None, -1
    # A very strong signal at the left edge makes a frame begin with zeros, so look back from the first one.
    # The mark of the FTDX10 is the surest, so that goes first.
    found = {radio_at(bits, p): p for p in range(one - 249, one + 1)}
    return found.get("FTDX10", found.get("FTDX101")), one


def find_frames(bits: str) -> tuple[list[bytes], int]:
    """Frames of which the next one starts exactly in time, and how many were lost in between."""
    frames: list[bytes] = []
    first = last = start = missed = None
    search = 0
    while True:
        if start is None:
            start, search = hunt(bits, search)
            if search < 0:
                break
            if start is None:
                continue
            if missed is not None and 0 < abs(start - missed) < 250:
                # A few clocks off: the fault may be in this very frame. Start again at the next.
                search, start, missed = start + 1702 * 8, None, None
                continue
        following = start + FRAME_BITS
        if following + 1702 * 8 > len(bits):
            break
        if radio_at(bits, following):
            frames.append(int(bits[start:following], 2).to_bytes(FRAME, "big"))
            first = start if first is None else first
            last = start
            start = following
        else:
            search, start, missed = start + 1702 * 8, None, following
    if not frames:
        return [], 0
    return frames, max(0, round((last - first) / FRAME_BITS) + 1 - len(frames))


def describe(frame: bytes) -> str:
    """Radio model and dial frequency, to compare with the radio."""
    ftdx10 = not any(frame[ROW : 2 * ROW])
    at = 3038 if ftdx10 else 3068
    vfo = int.from_bytes(frame[at : at + 4], "big")
    if not 30_000 <= vfo <= 75_000_000:
        return "frequency not recognised"
    return f"{'FTDX10' if ftdx10 else 'FTDX101'}, {vfo / 1e6:.6f} MHz"


def waterfall_png(frames: list[bytes]) -> bytes:
    """Main receiver, newest at the bottom, light = strong."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    invert = bytes(255 - v for v in range(256))
    rows = b"".join(b"\0" + f[:ROW].translate(invert) for f in frames)
    header = struct.pack(">IIBBBBB", ROW, len(frames), 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def judge(raw: bytes, seconds: float | None) -> tuple[str, list[bytes]]:
    """``good``, ``poor``, ``no-clock``, ``no-data`` or ``no-frames``, after printing why."""
    bits = to_bits(raw)
    print(f"  Received:       {len(bits)} bits")
    if len(bits) < 2 * FRAME_BITS:
        print("  No clock, or hardly any.")
        return "no-clock", []
    if seconds:
        print(f"  Pace:           {len(bits) / FRAME_BITS / seconds:.1f} frames per second (the radio sends about 25)")
    ones = bits.count("1")
    if ones in (0, len(bits)):
        print(f"  The data line is always {'high' if ones else 'low'}.")
        return "no-data", []
    frames, lost = find_frames(bits)
    print(f"  Good frames:    {len(frames)}")
    if not frames:
        print("  There is data, but no scope frames in it.")
        return "no-frames", []
    print(f"  Lost between:   {lost}")
    print(f"  Radio:          {describe(frames[-1])}")
    return ("good" if lost <= len(frames) // 100 else "poor"), frames


# ------------------------------------------------------------------ recording


def fail(message: str) -> None:
    raise SystemExit(f"Stopped: {message}")


def check_pi(model_file: Path = Path("/proc/device-tree/model")) -> str:
    try:
        model = model_file.read_text().rstrip("\0\n")
    except OSError:
        fail("this is not a Raspberry Pi. To judge a recording, use --file.")
    if not any(m in model for m in ("Raspberry Pi 3", "Raspberry Pi 4", "Compute Module 3", "Compute Module 4", "Zero 2")):
        fail(f"this test is for a Raspberry Pi 3, 4 or Zero 2 W (this is: {model}).")
    return model


def run(*command: str) -> str:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        fail(f"{command[0]}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def record(edge: str, seconds: float, folder: Path) -> tuple[bytes, float]:
    """Sets up the audio port, records, and puts it back."""
    source = folder / f"{NAME}.dts"
    source.write_text(overlay_source(edge))
    run("dtc", "-q", "-@", "-I", "dts", "-O", "dtb", "-o", str(folder / f"{NAME}.dtbo"), str(source))
    run("dtoverlay", "-d", str(folder), NAME)
    try:
        for _ in range(50):
            if Path(f"/proc/asound/{NAME}").exists():
                break
            time.sleep(0.2)
        else:
            fail("the audio port did not appear. The last lines of 'sudo dmesg' say why.")
        return read_card(seconds)
    finally:
        removed = subprocess.run(["dtoverlay", "-r", NAME], capture_output=True, text=True)
        if removed.returncode:
            print("  The audio port could not be put back; restart the Pi after the test.")


def read_card(seconds: float) -> tuple[bytes, float]:
    command = ["arecord", "-q", "-D", f"hw:CARD={NAME}", "-t", "raw", "-f", "S16_LE", "-c", "2", "-r", str(RATE)]
    command += ["--period-size=512", "--buffer-size=16384"]
    raw, began = bytearray(), None
    with tempfile.TemporaryFile() as messages:
        recorder = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=messages)
        try:
            # The first frames come up to a second after the heartbeat, so the clock starts at the first data.
            deadline = time.monotonic() + 5
            while (left := deadline - time.monotonic()) > 0:
                if not select.select([recorder.stdout], [], [], left)[0]:
                    break
                data = os.read(recorder.stdout.fileno(), 65536)
                if not data:
                    break
                if began is None:
                    began = time.monotonic()
                    deadline = began + seconds
                raw += data
            took = time.monotonic() - began if began else 0.0
        finally:
            recorder.kill()
            recorder.wait()
        messages.seek(0)
        if text := messages.read().decode(errors="replace").strip():
            print("  arecord says:   " + text.replace("\n", "\n                  "))
    return bytes(raw), took


# -------------------------------------------------------------------- program

ADVICE = {
    "good": "IT WORKS: this Pi can read the scope. Compare the frequency above with the radio,\n"
    "and look at the waterfall picture.",
    "poor": "ALMOST: there are scope frames, but too many are lost. Shorter wires may help.",
    "no-clock": "NO CLOCK. Is the radio on? Is ACC pin 5 on Pi pin 12, ACC pin 2 on a GND pin,\n"
    "and are ACC pins 11 and 12 joined? If all that is right, this method does not work.",
    "no-data": "CLOCK, BUT NO DATA. Is ACC pin 4 on Pi pin 38?",
    "no-frames": "DATA, BUT NO FRAMES. Check the wires. If they are right, the audio port does not follow\n"
    "this clock well enough. The recording can show what went wrong.",
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Test whether a Raspberry Pi 3 or 4 can read the radio's scope")
    ap.add_argument("--seconds", type=float, default=20, help="how long to record (default 20)")
    ap.add_argument("--edge", choices=["falling", "rising"], help="only try this clock edge (default: both)")
    ap.add_argument("--file", type=Path, help="judge this recording instead of making one")
    ap.add_argument("--out", type=Path, default=Path("."), help="folder for the recording and the picture")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    best, frames = "no-clock", []
    if args.file:
        print(f"Recording {args.file}")
        best, frames = judge(args.file.read_bytes(), None)
    else:
        print(check_pi())
        if os.geteuid() != 0:
            fail("start it with sudo.")
        for tool, package in (("dtc", "device-tree-compiler"), ("dtoverlay", "raspi-utils"), ("arecord", "alsa-utils")):
            if not shutil.which(tool):
                fail(f"{tool} is missing. Install it with: sudo apt install {package}")
        for edge in [args.edge] if args.edge else ["falling", "rising"]:
            print(f"\nRecording for {args.seconds:g} seconds, data on the {edge} clock edge")
            with tempfile.TemporaryDirectory() as folder:
                raw, took = record(edge, args.seconds, Path(folder))
            saved = args.out / f"scope-{edge}.raw"
            saved.write_bytes(raw)
            print(f"  Saved:          {saved}")
            result, found = judge(raw, took)
            order = ["no-clock", "no-data", "no-frames", "poor", "good"]
            if order.index(result) >= order.index(best):
                best, frames = result, found
            if result in ("good", "no-clock", "no-data"):
                break  # the other edge makes no difference
    if frames:
        picture = args.out / "scope.png"
        picture.write_bytes(waterfall_png(frames))
        print(f"  Waterfall:      {picture}")
    print("\n" + ADVICE[best])
    return 0 if best == "good" else 1


if __name__ == "__main__":
    sys.exit(main())
