# PiSCU-LAN

An open replacement for the Yaesu **SCU-LAN10** network interface, built on a Raspberry Pi 5.

The Pi connects to the radio (FTDX10, FTDX101D/MP or FT-710) by USB and speaks
the same UDP protocol on the network as the real SCU-LAN10. The existing Yaesu remote software
therefore works unchanged, with CAT, RX/TX audio and the spectrum scope.

## Status

In development. Tried in December 2026 on a Raspberry Pi 5 with an FTDX10:

| | |
|---|---|
| Yaesu's LAN software | Works: login, CAT, meters, RX audio and switching the radio on |
| ShackAssistant | CAT works and RX audio arrives |
| FT-Control | Not tried yet |
| Transmitting, TX audio | Not confirmed on a radio yet: use a dummy load |
| CAT over Bluetooth | Works: pairing and CAT. Transmitting and a lost link not confirmed yet |
| Spectrum scope | Works on the ACC cable: 25 frames per second |
| FTDX101D/MP, FT-710 | Not tried yet |

The answers to Yaesu's software were compared with a capture of a real SCU-LAN10. See
[docs/DESIGN.md](docs/DESIGN.md) for how the SCU-LAN10 works, the hardware, the software
architecture, the phases and the open questions.

## In short

- **Hardware:** Raspberry Pi 5, USB cable to the radio, 13.8 → 5 V power supply. For the scope of an
  FTDX10/FTDX101 also a cable from the radio's 13-pin ACC socket to the Pi's GPIO pins.
- **Scope:** on the FTDX10/FTDX101 it leaves the radio as SPI on the ACC socket, with the radio as
  master. The Pi 5's PIO hardware reads it, so no extra electronics are needed. The FT-710 sends it
  over USB.
- **Software:** Python/asyncio daemon with four UDP channels (CTRL, CAT, AUDIO, SCOPE) and a web
  interface.

## Install

You need a Raspberry Pi 5. There are two ways; both end in the same wizard in your browser.

### With the SD card image

1. Download `piscu-lan-….img.xz` from the [releases](https://github.com/PA5DJ/PiSCU-LAN/releases), if
   there is one yet.
2. Write it to an SD card (8 GB or larger) with [Raspberry Pi Imager](https://www.raspberrypi.com/software/):
   choose **Use custom** as the operating system.
3. Put the card in the Pi, connect it to your router **with a cable**, connect the radio and switch
   both on. Wait two minutes.
4. Open <http://piscu-lan.local> in a browser, or the Pi's address from your router's device list.

The image has no setup code, so do this within 30 minutes after switching the Pi on. After that the
wizard stays closed until the Pi starts again. Wi-Fi can be set in the wizard.

A screen on the Pi may ask for a new user. PiSCU-LAN does not need one; it is only for logging in on
the Pi itself, and there is no login for that until you make it.

### On an existing Raspberry Pi OS

This needs the 64-bit version; Lite is enough. Log in on the Pi and run:

```sh
curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo bash
```

At the end it shows a web address and a setup code. Open the address in a browser.

### The web interface

The wizard finds
the radio, shows how to wire the scope, sets your login and, if you want, the network. After that the
same address shows the status, a live scope, settings, network, users, log and updates.

- **Network:** the router gives the Pi its address (DHCP) unless you choose a fixed one, for the cable
  and for each Wi-Fi network. Several Wi-Fi networks can be saved, in order of preference. A changed
  address must be confirmed within 3 minutes, otherwise the old settings come back, so a mistake does
  not lock you out. A cable is better for the radio's sound than Wi-Fi.
- **Users:** up to 10, each with a username of 4 to 32 and a password of 10 to 32 characters. One can be
  connected at a time, and each can change all settings.
- **Radio menu:** the wizard lists the settings from Yaesu's SCU-LAN10 manual, such as CAT-1 RATE
  38400bps.

Updating from the web interface runs the installer again; that works on a real Raspberry Pi 5.

The radio's USB cable provides:

- **Audio interface:** streams both ways all the time a client is connected. CAT decides when the
  radio transmits.
- **Serial port "Enhanced":** CAT, passed on as it is.
- **Serial port "Standard":** PTT and keying lines. PiSCU-LAN never opens it, because that alone can
  key the transmitter.

Do the first transmit tests into a dummy load, and keep the radio's VOX off: with audio always
streaming it could key the transmitter.

### Wiring the 13-pin ACC socket to the Pi (FTDX10/FTDX101)

This cable carries the scope only; CAT and audio go over USB. The FT-710 does not need it. You need
a 13-pin DIN plug, four 470 Ω resistors and five wires. **Switch off the radio and the Pi first.**

```
 Radio, 13-pin ACC plug                   Raspberry Pi 5, 40-pin header

  4  DATA 2 ─────[ 470 Ω ]─────────────── pin 16  (GPIO 23)
  6  CS ─────────[ 470 Ω ]─────────────── pin 18  (GPIO 24)
  2  GND ──────────────────────────────── pin 20  (GND)
  5  CLOCK ──────[ 470 Ω ]─────────────── pin 22  (GPIO 25)

 11  CNT RX ─────[ 470 Ω ]───┐
 12  CNT TX ─────────────────┘            inside the plug, not to the Pi
```

On the Pi, the four wires sit next to each other in the outer row (the even pins):

```
            inner row   outer row (edge of the board)
                 15  |  16   DATA 2
                 17  |  18   CS
                 19  |  20   GND
                 21  |  22   CLOCK
```

All 13 pins of the radio's socket:

| ACC pin | Name | Connect to |
|---|---|---|
| 1 | POWER ON | nothing |
| **2** | GND | **Pi pin 20** |
| 3 | DATA 1 | nothing |
| **4** | DATA 2 | **Pi pin 16**, through 470 Ω |
| **5** | CLOCK | **Pi pin 22**, through 470 Ω |
| **6** | CS | **Pi pin 18**, through 470 Ω |
| 7 | 3.3 V | nothing |
| 8 | 13.8 V | **nothing: this destroys the Pi** |
| 9 | (PTT) | nothing |
| 10 | (SEND) | nothing |
| **11** | CNT RX | **ACC pin 12**, through 470 Ω |
| **12** | CNT TX | **ACC pin 11**, through 470 Ω (the same resistor) |
| 13 | GND | nothing |

- **Pin numbers:** use the numbers moulded in the plug or the drawing in the radio's manual. The
  solder side is the mirror image of the front.
- **The link between 11 and 12** answers the radio's once-a-second "alive" message. Without it the
  radio sends no scope data.
- **Before connecting the Pi,** check with a multimeter that there is no 13.8 V on the four wires
  and no short to pin 8. The Pi's pins take 3.3 V at most. The
  [Yaesu_ACC_Spectrum](https://github.com/mm5agm/Yaesu_ACC_Spectrum) project measured 3.3 V on
  these signals, but this cable has not been tried on a Pi yet.
- **To test:** `sudo systemctl stop piscu-lan`, then `sudo /opt/piscu-lan/bin/piscu-acc-dump`. It
  should show about 25 frames per second. Afterwards: `sudo systemctl start piscu-lan`.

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
  program is tested in simulation with real FTDX10 frames. RX audio works with an FTDX10; the scope
  has not run on hardware here yet.
- **Phase 4, software part:** PTT safety (maximum transmit time, unkey on link loss, stop repeated
  until the radio confirms) and TX audio (ALSA via `aplay`). Not yet confirmed on a
  radio: test into a dummy load first, and check that the log says "transmitting". If it does not,
  the PTT safety does not recognise how your software keys the radio. A program or Pi that hangs is restarted and then unkeys
  the radio; also set the radio's own TX TIME OUT TIMER. Yaesu's software can switch on an
  FTDX10 through the Pi.
- **Phase 5, mostly done:** installer and web interface with installation wizard, network settings and
  users, tested automatically on 64-bit ARM Linux. A read-only SD card is still to do.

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
[sculan10-protocol](https://github.com/greenclock/sculan10-protocol) specification (MIT), completed
with captures of Yaesu's own software and a real SCU-LAN10.

## CAT over Bluetooth

The Pi can also give a program the radio's CAT port as a Bluetooth serial port (SPP), for a computer or
Android device without a network. It carries CAT only, no sound or scope. One client can be connected at a
time, on the network or on Bluetooth; the other has to wait. iPhones and iPads do not support SPP.

1. In the web interface, open **Bluetooth**, switch it on and choose **Pair a new device**.
2. Add the Pi in the Bluetooth settings of the computer, compare the codes and choose **Pair** on both.
3. In the program, choose the outgoing COM port that Windows made for the Pi. Any baud rate works. Set PTT
   to CAT, as RTS and DTR do nothing.

The PTT safety works here too, but Bluetooth has no keepalives: when the link drops, it can take about
20 seconds before the Pi notices and stops a transmission.

## Security

The SCU-LAN10 protocol has no real encryption. Do not expose it directly to the internet; use a
VPN (for example WireGuard on the Pi). The same goes for the web interface: it uses plain HTTP. The
login is shared by both, so choose a password you use nowhere else.

## Credits

Reading the scope from the ACC socket builds on the work of others:

- [mm5agm](https://github.com/mm5agm), author of
  [Yaesu_ACC_Spectrum](https://github.com/mm5agm/Yaesu_ACC_Spectrum) (GPL-3.0), for measuring the ACC
  socket and the layout of the scope frames.
- [Eugene YO9VA](https://github.com/Eugen68), for the FTDX10 support and captures in that project.

PiSCU-LAN contains no code from that project. Two excerpts of its captures are used as
[test data](tests/data/README.md).

## Disclaimer

Not affiliated with Yaesu Musen. "Yaesu", "SCU-LAN10", "FTDX10", "FTDX101" and "FT-710" are
trademarks of their respective owners and are used descriptively only. This project contains no
Yaesu firmware or software.

## License

GPL-3.0, see [LICENSE](LICENSE).
