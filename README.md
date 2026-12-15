# PiSCU-LAN

An open replacement for the Yaesu **SCU-LAN10** network interface, built on a Raspberry Pi 5.

The Pi connects to the radio (FTDX10, FTDX101D/MP or FT-710) by USB and speaks
the same UDP protocol on the network as the real SCU-LAN10. The existing Yaesu remote software and
FT-Control therefore work unchanged, with CAT, RX/TX audio and the spectrum scope.

Status: in development, tested with simulated hardware only. See [docs/DESIGN.md](docs/DESIGN.md) for how the SCU-LAN10 works, the
hardware, the software architecture, the phases and the open questions.

## In short

- **Hardware:** Raspberry Pi 5, USB cable to the radio, 13.8 → 5 V power supply. For the scope of an
  FTDX10/FTDX101 also a cable from the radio's 13-pin ACC socket to the Pi's GPIO pins.
- **Scope:** on the FTDX10/FTDX101 it leaves the radio as SPI on the ACC socket, with the radio as
  master. The Pi 5's PIO hardware reads it, so no extra electronics are needed. The FT-710 sends it
  over USB.
- **Software:** Python/asyncio daemon with four UDP channels (CTRL, CAT, AUDIO, SCOPE) and a web
  interface.

## Install

You need a Raspberry Pi 5 with Raspberry Pi OS (64-bit, Lite is enough), on your network. Log in on
the Pi and run:

```sh
curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo bash
```

At the end it shows a web address and a setup code. Open the address in a browser; the wizard finds
the radio, shows how to wire the scope and sets your login. After that the same address shows the
status, settings, log and updates.

The installer has not been run on a Pi yet.

The radio's USB cable provides:

- **Audio interface:** streams both ways all the time a client is connected. CAT decides when the
  radio transmits.
- **Serial port "Enhanced":** CAT, passed on as it is.
- **Serial port "Standard":** PTT and keying lines. PiSCU-LAN never opens it, because that alone can
  key the transmitter.

Do the first transmit tests into a dummy load, and keep the radio's VOX off: with audio always
streaming it could key the transmitter.

### Scope wiring (FTDX10/FTDX101)

Switch off the radio and the Pi first. The Pi's pins take 3.3 V at most, and other ACC pins carry
13.8 V: connect only these.

| Signal | Radio, ACC socket | Pi, 40-pin header |
|---|---|---|
| Data (DATA2) | pin 4 | pin 16, through 470 Ω |
| CS | pin 6 | pin 18, through 470 Ω |
| Clock | pin 5 | pin 22, through 470 Ω |
| Ground | pin 2 | pin 20 |

Also join ACC pin 12 to ACC pin 11 through 470 Ω: without it the radio sends no scope data. This
wiring has not been tried on a Pi yet; measure the signal levels first.

### Connecting

In FT-Control (Connection Setup), the Yaesu software or ShackAssistant:

| Field | Value |
|---|---|
| Host | the Pi's IP address |
| Port | 50000; leave CAT, Audio and Scope on `auto` (50001-50003) |
| User, Password | as chosen in the wizard |
| Format | any; PCM (16 kHz) is the best, u-Law (8 kHz) uses the least bandwidth |
| Send / receive buffer | 200 ms / 100 ms |

## Development

Done so far:

- **Phase 1:** the protocol library in `src/piscu_lan/protocol` (framing, obfuscation and message
  bodies, no I/O) and `piscu-decode` for packets copied from Wireshark.
- **Phase 2:** the emulator server `piscu-lan`: login, sessions, keepalives and CAT over LAN to the
  radio's serial port, plus a simulated radio and a test client `piscu-client`.
- **Phase 3:** RX audio (ALSA via `arecord`, 16 kHz stereo, 10 ms packets) and the spectrum scope
  (ACC socket through the Pi 5's PIO, or FT4222; 25 frames/s), plus simulated sources. The PIO
  program is tested in simulation with real FTDX10 frames; neither has run on hardware here yet.
- **Phase 4, software part:** PTT safety (maximum transmit time, unkey on link loss, stop repeated
  until the radio confirms) and TX audio (ALSA via `aplay`). Not yet tried on a
  radio: test into a dummy load first. Remote power-on and a hardware watchdog are still to do.
- **Phase 5, started:** installer and web interface with installation wizard.

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # Windows: .venv\Scripts\pip
.venv/bin/pytest

# Emulator with simulated radio, audio and scope, and a client talking to it:
.venv/bin/piscu-lan --simulate
.venv/bin/piscu-client 127.0.0.1 "FA;" "MD0;" "ID;"
.venv/bin/piscu-client 127.0.0.1 --listen 10 --record rx.wav --scope

# Transmit a 16 kHz 16-bit WAV file. With a real radio this puts it on the air!
.venv/bin/piscu-client 127.0.0.1 --transmit tx.wav

# Phase 0 on the Pi: check the scope source
.venv/bin/piscu-acc-dump --frames 100 --out frames.bin     # FTDX10/FTDX101: ACC socket
.venv/bin/piscu-scope-dump --frames 100 --out frames.bin   # FT-710: the radio's FT4222

# With a real radio (CAT serial port), using a config file:
.venv/bin/piscu-lan -c config/piscu-lan.example.toml --radio /dev/ttyUSB0

.venv/bin/piscu-decode 5a5a0e00000101a0a15e585d595a5b585956
```

Settings are in [config/piscu-lan.example.toml](config/piscu-lan.example.toml).

The protocol implementation follows the reverse-engineered
[sculan10-protocol](https://github.com/greenclock/sculan10-protocol) specification (MIT).

## Security

The SCU-LAN10 protocol has no real encryption. Do not expose it directly to the internet; use a
VPN (for example WireGuard on the Pi). The same goes for the web interface: it uses plain HTTP. The
login is shared by both, so choose a password you use nowhere else.

## Disclaimer

Not affiliated with Yaesu Musen. "Yaesu", "SCU-LAN10", "FTDX10", "FTDX101" and "FT-710" are
trademarks of their respective owners and are used descriptively only. This project contains no
Yaesu firmware or software.

## License

GPL-3.0, see [LICENSE](LICENSE).
