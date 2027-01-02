"""Records what an SPE Expert amplifier (1.3K-FA, 1.5K-FA, 2K-FA) says, for the plugin of docs/PLAN-SPE.md.

It only asks: for the status (90) and for the display (80). It presses no key, and it stops when the amplifier is not in STANDBY.
Needs Python and pyserial. Close SPE's own program first: only one can use the port.

    python record.py                 the serial ports there are
    python record.py COM5            records to spe-<date>.jsonl
    python record.py AQ03WJ4GA       the same, by the serial number of its USB chip (FTDI, on Windows)

    python record.py COM5 --watch 120   two minutes long each display that is new, while you go through the menus on the amplifier itself

The serial number is for when two ports have the same name: Windows allows that with a Bluetooth port, and the name can then open the other.

Use Windows when you can: Linux raises DTR and RTS for a moment when a port opens, and those lines can switch the amplifier.
"""

import argparse
import json
import re
import sys
import time

STATUS, DISPLAY = 0x90, 0x80
LISTEN, SCREEN, WATCH = 0.3, 3.0, 0.2  # s, after each question
RADIO = (0x10C4, 0xEA70)  # a Yaesu radio: opening its second port can key the transmitter
STATE = re.compile(rb",(\w{3}),([SO]),([RT]),")


def choose(name, ports, windows=sys.platform == "win32"):
    """What to open for a name or a serial number, or why not: (what, problem)."""
    found = [p for p in ports if p.serial_number and p.serial_number == name] or [p for p in ports if p.device.lower() == name.lower()]
    if not found:
        return None, "There is no such port."
    if any((p.vid, p.pid) == RADIO for p in found):
        return None, "That is the port of a Yaesu radio: it stays closed."
    if len(found) > 1:
        return None, "Two ports have this name, and it can open the wrong one. Give the serial number of its USB chip."
    p = found[0]
    if windows and name == p.serial_number and p.vid == 0x0403:  # the device itself, whatever the name belongs to
        return f"\\\\?\\FTDIBUS#VID_{p.vid:04X}+PID_{p.pid:04X}+{p.serial_number}#0000#{{86e0d1e0-8089-11d0-9ce4-08003e301f73}}", ""
    if sum(one.device == p.device for one in ports) > 1:
        return None, "Two ports have this name, and it can open the wrong one. Give this one another number in Windows first."
    return p.device, ""


def record(port, file, ask, watch=0.0) -> bool:
    began = time.monotonic()

    def keep(**what):
        file.write(json.dumps({"t": round(time.monotonic() - began, 3), **what}) + "\n")
        file.flush()

    def question(code, wait):
        keep(out=f"{code:02x}")
        port.write(bytes((0x55, 0x55, 0x55, 1, code, code)))
        heard, until = b"", time.monotonic() + wait
        while time.monotonic() < until:
            data = port.read(max(1, port.in_waiting))
            if data:
                keep(**{"in": data.hex()})
                heard += data
            else:
                time.sleep(0.005)
        return heard

    def standby():
        found = STATE.search(question(STATUS, LISTEN))
        if not found:
            print("The amplifier does not answer. Is it switched on, and is this its port?")
        elif found[2] != b"S" or found[3] != b"R":
            print("The amplifier is not in STANDBY, or it transmits. Put it in STANDBY yourself, and start again.")
        else:
            return found[1].decode()
        return None

    keep(lines={name: bool(getattr(port, name)) for name in ("cts", "dsr", "ri", "cd")})
    kind = standby()
    if kind is None:
        return False
    print(f"It answers as {kind}, in STANDBY.")
    for _ in range(5):
        question(STATUS, LISTEN)
    if watch:
        print(f"Go through the menus on the amplifier itself now, {watch:g} s long.", flush=True)
        seen, until = set(), time.monotonic() + watch
        while time.monotonic() < until:
            heard = question(DISPLAY, WATCH)
            if len(heard) > 300 and heard not in seen:
                seen.add(heard)
                print(f"  display {len(seen)}", flush=True)
            if standby() is None:
                return False
        return True
    while True:
        name = ask("Choose a screen on the amplifier itself and take a photo of it.\nType a name for it and press Enter, or only Enter to finish: ").strip()
        if not name:
            return True
        if standby() is None:
            return False
        keep(screen=name)
        print(f"  {len(question(DISPLAY, SCREEN))} bytes")
        question(STATUS, LISTEN)


def main():
    from serial import Serial
    from serial.tools import list_ports

    parser = argparse.ArgumentParser(description="Records what an SPE Expert amplifier says. It presses no key.")
    parser.add_argument("port", nargs="?")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--watch", type=float, default=0.0, metavar="SECONDS")
    args = parser.parse_args()
    ports = list(list_ports.comports())
    if args.port is None:
        for p in ports:
            print(f"{p.device}  {p.serial_number or ''}  {p.description}{'  (a Yaesu radio, not this one)' if (p.vid, p.pid) == RADIO else ''}")
        return 0 if ports else "There are no serial ports."
    where, problem = choose(args.port, ports)
    if problem:
        return problem
    if input("Is the amplifier in STANDBY, and can nobody transmit now? Type yes: ").strip().lower() != "yes":
        return "Nothing was opened."
    port = Serial(None, args.baud, timeout=0.05, write_timeout=1)
    port.dtr = port.rts = False  # before it opens: RTS high for a second is what switches it on
    port.port = where
    path = time.strftime("spe-%Y%m%d-%H%M%S.jsonl")
    port.open()
    try:
        with open(path, "w", encoding="utf-8") as file:
            done = record(port, file, input, args.watch)
    finally:
        port.close()
    print(f"Kept in {path}. Did the amplifier switch on, off or show anything odd when this began or ended? Write that down too.")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
