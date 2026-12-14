# PiSCU-LAN

An open replacement for the Yaesu **SCU-LAN10** network interface, built on a Raspberry Pi.

The Pi connects to the radio (FTDX10, FTDX101D/MP or FT-710) with a single USB cable and speaks
the same UDP protocol on the network as the real SCU-LAN10. The existing Yaesu remote software and
FT-Control therefore work unchanged, with CAT, RX/TX audio and the spectrum scope.

Status: design phase. See [docs/DESIGN.md](docs/DESIGN.md) for how the SCU-LAN10 works, the
hardware, the software architecture, the phases and the open questions.

## In short

- **Hardware:** Raspberry Pi 4/5, USB cable to the radio, 13.8 → 5 V power supply. Optionally an
  ESP32 as a helper (power-on via ACC, PTT watchdog, display).
- **Scope:** leaves the radio digitally through an FTDI FT4222 (USB-to-SPI), only visible when the
  menu *SCU-LAN10 = ON*. The Pi reads it directly.
- **Software:** Python/asyncio daemon with four UDP channels (CTRL, CAT, AUDIO, SCOPE), a web
  interface and optional `rigctld`.

## Development

Done so far:

- **Phase 1:** the protocol library in `src/piscu_lan/protocol` (framing, obfuscation and message
  bodies, no I/O) and `piscu-decode` for packets copied from Wireshark.
- **Phase 2:** the emulator server `piscu-lan`: login, sessions, keepalives and CAT over LAN to the
  radio's serial port, plus a simulated radio and a test client `piscu-client`.
- **Phase 3:** RX audio (ALSA via `arecord`, 16 kHz stereo, 10 ms packets) and the spectrum scope
  (FT4222 via LibFT4222, 25 frames/s), plus simulated sources. Scope reading is untested on hardware.

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # Windows: .venv\Scripts\pip
.venv/bin/pytest

# Emulator with simulated radio, audio and scope, and a client talking to it:
.venv/bin/piscu-lan --simulate
.venv/bin/piscu-client 127.0.0.1 "FA;" "MD0;" "ID;"
.venv/bin/piscu-client 127.0.0.1 --listen 10 --record rx.wav --scope

# Phase 0 on the Pi: read scope frames straight from the radio's FT4222
.venv/bin/piscu-scope-dump --frames 100 --out frames.bin

# With a real radio (CAT serial port), using a config file:
.venv/bin/piscu-lan -c config/piscu-lan.example.toml --radio /dev/ttyUSB0

.venv/bin/piscu-decode 5a5a0e00000101a0a15e585d595a5b585956
```

Settings are in [config/piscu-lan.example.toml](config/piscu-lan.example.toml).

The protocol implementation follows the reverse-engineered
[sculan10-protocol](https://github.com/greenclock/sculan10-protocol) specification (MIT).

## Security

The SCU-LAN10 protocol has no real encryption. Do not expose it directly to the internet; use a
VPN (for example WireGuard on the Pi).

## Disclaimer

Not affiliated with Yaesu Musen. "Yaesu", "SCU-LAN10", "FTDX10", "FTDX101" and "FT-710" are
trademarks of their respective owners and are used descriptively only. This project contains no
Yaesu firmware or software.

## License

GPL-3.0, see [LICENSE](LICENSE).
