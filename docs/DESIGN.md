# PiSCU-LAN: design of an open SCU-LAN10 replacement

Status: draft, December 2026.

## 1. Goal

A Raspberry Pi that behaves on the network exactly like a Yaesu SCU-LAN10, so existing clients
work unchanged:

- Yaesu **SCU-LAN10 Network Remote Control Software** (Windows)
- **FT-Control** and other clients of the open SCU-LAN10 protocol (see sources)

Target radios: FTDX10, FTDX101D/MP, FT-710.

On top of that, since it is a Linux computer anyway:

- a web interface of its own (settings, status, a simple scope in the browser)
- optionally hamlib `rigctld` or a virtual COM port for logging programs, so the radio's only USB
  port is not "taken" by the SCU-LAN10

Non-goals for version 1: remote CW keying (the real SCU-LAN10 cannot do that either), IPv6, and
emulating the Yaesu Setting Tool (settings are done through the web interface).

## 2. How the real SCU-LAN10 works

The SCU-LAN10 is a small USB host with a network port, plus a second cable to the radio's 13-pin
ACC socket:

```
 Radio (FTDX10 / FTDX101 / FT-710)                  SCU-LAN10                    PC
 ┌────────────────────────────────┐  USB A-B   ┌─────────────┐   UDP 50000-3  ┌──────────────┐
 │ CP2105 dual UART  → CAT        │───────────►│ USB host    │◄──────────────►│ Yaesu remote │
 │ C-Media codec     → RX/TX audio│            │ + protocol  │   (Ethernet)   │ software     │
 │ ACC 13-pin DIN: SPI → scope    │───────────►│ SPI slave   │                └──────────────┘
 │ (FT-710: FT4222H on USB)       │            │             │
 └────────────────────────────────┘            └─────────────┘
```

Key facts (sources at the end):

| Part | Details |
|---|---|
| CAT | CP2105, "Enhanced COM Port", 38400 baud 8N1 (the manual mentions both 38400 and 115200: verify) |
| Audio | USB audio codec inside the radio. Menu: MOD SOURCE = REAR/USB, VOX SELECT = DATA/USB |
| Scope, FTDX10 / FTDX101 | SPI on the **ACC socket**, the radio is the SPI **master** (measured by the Yaesu_ACC_Spectrum project, see below) |
| Scope, FT-710 | FTDI **FT4222H** USB-to-SPI bridge inside the radio, VID:PID `0403:601c`, only present with menu **SCU-LAN10 = ON** (EX030126). It stands in for the ACC route |
| Network | Factory IP 192.168.49.1, user/password `defaultuser`, UDP 50000–50003 (configurable 49990–50009) |
| Remote power-on | Probably ACC pin 1 (POWER ON); not yet measured |

### The ACC socket

Pinout, with what the
[Yaesu_ACC_Spectrum](https://github.com/mm5agm/Yaesu_ACC_Spectrum) project (GPL-3.0, ESP32-S3,
FTdx101MP and FTDX10) measured on each line:

| Pin | Name | Direction | Function | Connect? |
|---|---|---|---|---|
| 1 | POWER ON | in | Remote power-on | Not for the scope (phase 4) |
| 2 | GND | | Ground | Yes |
| 3 | DATA 1 | out | SPI data line 1, idle so far | Optional |
| 4 | DATA 2 | out | SPI data: the scope frames | **Yes** |
| 5 | CLOCK | out | SPI clock, ~2 MHz, idles high | **Yes** |
| 6 | CS | out | SPI chip select, low once per frame, 25 times a second | **Yes** |
| 7 | 3.3 V | out | Via 1 kΩ | No |
| 8 | 13.8 V | out | Fused supply | No |
| 9 | (PTT) | | | No |
| 10 | (SEND) | | | No |
| 11 | CNT RX | in | Control serial into the radio, 115200 Bd: heartbeat reply | **Yes** (see below) |
| 12 | CNT TX | out | Control serial out of the radio: heartbeat `alive\0` once a second | **Yes** |
| 13 | GND | | Second ground | No |

All logic is 3.3 V. The project puts a 470 Ω resistor in series with every signal line.

**The heartbeat.** The radio only streams while something answers its heartbeat: once a second it
sends `alive` and a zero byte on pin 12. Echoing that back on pin 11 within about 10 ms is enough,
and a plain wire link between pin 12 and pin 11 does it. The first frame comes one heartbeat after
the first answer; without answers the stream stops within 2–3 s.

**The frame.** 4096 bytes, SPI mode 2 (mode 3 flips bits), layout measured on the FTdx101MP and
the FTDX10:

| Bytes | Content |
|---|---|
| 0–849 | Main receiver scope row, 850 points, low frequency first, inverted (0 = strongest) |
| 850–1699 | Sub receiver row (all zero on an FTDX10) |
| 1700–1899 | Main AF-FFT; byte 1700 is its DC point and always `01` |
| 1900–2299 | Main audio oscilloscope (max/min pairs around 128) |
| 2300–2899 | Sub audio scope (zero on an FTDX10) |
| 2900–3101 | Settings: VFO, span, scope mode, left edge, audio-scope settings (positions differ per model) |
| 3102–4095 | Zero |

### Conclusion for the scope

The network scope frame is this ACC frame, **forwarded unchanged**. The layout explains everything
the protocol spec found by observation: the "boundary marker ≤ 1 near byte 1700" is the AF-FFT's
DC point, `marker // 2 = 850` is one receiver row, and the "reference block around 233" is the
AF-FFT. (On an FTDX10 the spec's marker heuristic stops at byte 850, where the empty sub row
starts; PiSCU-LAN therefore uses the fixed rows, not the marker.)

A Raspberry Pi cannot reliably be the SPI **slave** at 2 MHz (see section 5), so on the FTDX10 and
FTDX101 an ESP32-S3 reads the ACC socket and passes the frames to the Pi over USB. On the FT-710
the Pi reads the internal FT4222 directly.

## 3. The network protocol (summary)

Based on the reverse-engineered `sculan10-protocol` specification (MIT licence, compatible with
this repo's GPL-3.0). Everything is UDP, no TCP.

| Port | Channel | Channel ID | Content |
|---|---|---|---|
| 50000 | CTRL | 0xFC | login, setup, keepalives |
| 50001 | CAT | 0xFD | Yaesu CAT text (`FA;` → `FA007074000;`), plus unsolicited meters `RM1…RM6` |
| 50002 | AUDIO | 0xFE | RX: 16 kHz, 16-bit, stereo PCM, 10 ms per packet (~100/s). TX: 4-byte session prefix + the same shape (inner header unverified) |
| 50003 | SCOPE | 0xFA | 4096 bytes per packet, ~25/s, one sweep line per packet |

Framing: `5A 5A` + length (LE) + `00 01` + 8-byte header (XORed with a per-packet key) + body
(XORed with the key and a fixed table). This is obfuscation, not encryption: no real security.

Session: 5 keepalives → auth (username/password, 33 bytes each) → reply with session ID →
setup per channel → keepalives every second. If the keepalives stop, the session is gone.

What the emulator must do as a **server** is the mirror image of what the existing clients do. The
hard parts are the values the spec does not explain yet (see section 8).

## 4. Hardware

### FTDX10 / FTDX101: Raspberry Pi + ESP32-S3 (recommended)

| Part | Choice | Note |
|---|---|---|
| Computer | Raspberry Pi 4 (2 GB) or Pi 5 | A Pi 3B+ probably works too, but USB and Ethernet share one bus there |
| Network | Built-in Ethernet | No Wi-Fi for the audio |
| Radio, CAT + audio | USB A-B cable to the radio | |
| Radio, scope | ESP32-S3 DevKitC-1 (N16R8) on the ACC socket, USB to the Pi | Runs the Yaesu_ACC_Spectrum firmware unchanged |
| ACC wiring | 13-pin DIN plug, 470 Ω series resistors, link pin 12 → pin 11 | Pins 2, 3, 4, 5, 6, 11, 12; nothing else |
| Power | 13.8 V → 5 V/3 A step-down (e.g. 5 V 5 A buck) | Preferably fused, with ferrite. Pi 5: 5 V 5 A. The ESP32 is powered from the Pi's USB |
| Storage | SD card with read-only root (overlayfs) | Survives power loss |
| Enclosure | Metal, grounded | RF in the shack |

The ESP32 wiring (from the Yaesu_ACC_Spectrum hardware notes): ACC 5 CLOCK → GPIO10, ACC 4 DATA2
→ GPIO11, ACC 6 CS → GPIO13, ACC 3 DATA1 → GPIO14 (optional), ACC 2 → GND, each signal through
470 Ω. The heartbeat link joins ACC 12 and ACC 11, through 470 Ω on each side.

### FT-710: Raspberry Pi only

The same without the ESP32: the scope comes over the USB cable from the radio's FT4222.

### Extension: power and safety via ACC (phase 4)

A small board on the GPIO header:

- optocoupler or MOSFET to ACC pin 1 (POWER ON), after checking what the line expects
- voltage divider (13.8 V → 3.3 V) to sense whether the radio has power
- hardware watchdog on PTT: if the Pi stalls, the transmitter is released after x seconds
- optionally the heartbeat answered by the Pi's UART (GPIO14/15) instead of the wire link, so the
  Pi can switch the scope stream off

## 5. The role of an ESP32

On the FTDX10 and FTDX101 the radio is the SPI master on the ACC socket: it drives the ~2 MHz
clock and sends a 4096-byte frame 25 times a second. The reader must be an SPI **slave**.

| Option | How | Verdict |
|---|---|---|
| A. Pi 4 as SPI slave | The BCM2711's BSC slave peripheral | No: its FIFO holds a few bytes, so at 2 MHz it has to be emptied every few tens of microseconds, which Linux cannot do |
| B. Pi 5 as SPI slave | RP1's SPI4 is slave-capable hardware | Not yet: the Linux `dw-spi` driver's target mode had not reached a released kernel when checked (December 2026). Direct register access is possible but experimental |
| C. Bit-banging on the Pi | GPIO sampling (pigpio) | No: 2 MHz is too fast to sample reliably from user space |
| **D. ESP32-S3 bridge** | ESP32-S3 SPI slave with DMA, frames to the Pi over native USB | **Yes.** Proven on the FTdx101MP and FTDX10 by Yaesu_ACC_Spectrum, ~€10, ~100 kB/s over USB |
| E. RP2040 (Pico) bridge | PIO state machine as SPI slave, USB to the Pi | Possible and cheaper, but needs firmware written first |

**Recommendation: D**, with the Yaesu_ACC_Spectrum firmware as it is. PiSCU-LAN reads its USB
stream (`scope.source = "esp32"`, `scope/acc_serial.py`). The firmware's packet format:

```
'Y' 'A' | type: 'F' frame, 'T' status text | flags: bit 0 = cut short
        | length u16 LE | sequence u16 LE | payload
```

The board shows up as USB `303A:1001` (`/dev/ttyACM0`); `scope.port = "auto"` finds it. Open it with
DTR and RTS low: toggling them resets the ESP32-S3. Status text comes every 5 s (frames, lost
packets, edge counts per line). Because the firmware is GPL-3.0, like this project, it may later be
included here (for example with a "Pi mode" that leaves out the web server).

Other useful ESP32 jobs (phase 4): power-on via ACC pin 1, PTT watchdog, status LEDs.

## 6. Software architecture (on the Pi)

Language: Python 3.11+ with `asyncio`. The data streams are small (audio ~64 kB/s, scope
~100 kB/s), which Python handles easily on a Pi 4. Should latency become a problem, the audio path
can move to Rust/C later.

```mermaid
flowchart LR
  subgraph Radio
    CP[CP2105 CAT]
    AC[USB audio codec]
    ACC[ACC SPI scope<br/>via ESP32-S3]
  end
  subgraph Pi["Raspberry Pi: piscu-lan daemon"]
    CATB[cat_bridge<br/>serial port, queue, polling]
    AUD[audio_bridge<br/>ALSA 48k ↔ 16k, jitter buffer]
    SCO[scope_source<br/>ESP32 USB or FT4222 → frames]
    PROT[sculan_server<br/>UDP 50000-50003, sessions]
    WEB[web UI + config]
    RIG[rigctld / virtual COM<br/>optional]
    SAFE[safety<br/>PTT timeout, session loss → RX]
  end
  CP <--> CATB
  AC <--> AUD
  ACC --> SCO
  CATB <--> PROT
  AUD <--> PROT
  SCO --> PROT
  CATB <--> RIG
  PROT --> SAFE --> CATB
  WEB --- PROT
  PROT <-->|UDP| PC[Yaesu remote software / FT-Control]
```

Modules:

| Module | Job |
|---|---|
| `protocol/` | Framing, XOR header and body, encode/decode. Pure, no I/O, fully unit-tested against recorded packets |
| `sculan_server` | Four UDP sockets, handshake, session management (one client at a time), keepalive timeouts |
| `cat_bridge` | Serial port to the radio. One queue, so the network client, polling and rigctld don't interfere. Forwards `RM` meter values periodically |
| `audio_bridge` | ALSA capture from the radio codec → resample to 16 kHz → 10 ms packets. TX: the reverse, with a jitter buffer |
| `scope_source` | Read frames from the ESP32 ACC bridge (FTDX10/FTDX101) or the FT4222 (FT-710); forward them unchanged (4096 bytes, ~25/s) |
| `safety` | PTT off on session loss, maximum TX time, PTT off at startup |
| `web` | Status, IP/port/account settings, logs, live scope in the browser |
| `tools/` | Packet sniffer/decoder for Wireshark captures, scope frame dumper |

Configuration in one file (`/etc/piscu-lan.toml`): radio type, serial port, audio device, UDP base
port, accounts (store passwords hashed, even though they cross the wire almost in the clear).

## 7. Phases

| Phase | Goal | Done when |
|---|---|---|
| 0. Research | Radio on the Pi, `lsusb`. ESP32-S3 on the ACC socket, `piscu-acc-dump` shows frames. Capture traffic from a real SCU-LAN10 (if one is available or can be borrowed) | Raw scope frames saved |
| 1. Protocol library | `protocol/` with tests against the example packets from the spec | Decode/encode matches all examples |
| 2. CAT over LAN | Server with login + CAT channel. FT-Control / Yaesu software can log in and control frequency/mode | Frequency changes from the PC |
| 3. RX audio and scope | Audio and scope channels | Receive audio audible, scope visible in the Yaesu software |
| 4. TX audio and safety | Pin down the TX packet format, PTT watchdog, ACC power-on (optionally ESP32 helper) | Safe remote transmitting, remote power on/off |
| 5. Finishing | Web UI, rigctld, read-only image, install script, documentation | Flash the image and it works |

Status (December 2026): phase 1 done. Phases 2 and 3 work against simulated sources (radio, audio,
scope) and the project's own test client (`piscu-client`); still to verify with a real radio and
with the Yaesu software or FT-Control. The ESP32 scope source is tested against real FTDX10
captures from the Yaesu_ACC_Spectrum project. Phase 0 still needs the radio on a Pi.

Choices made in phase 2 where the spec is silent (marked `UNVERIFIED` in the code):

- Setup acks echo the channel id of the request.
- A CTRL keepalive is acked; keepalives on data ports are not.
- The server sends each CAT reply once (clients send each command twice; duplicates are dropped
  by `cmd_seq`).
- Meters are polled (`cat.poll_commands`, default `RM1;`) and forwarded like the real unit's
  unsolicited `RM` frames. Which `RM` numbers the Yaesu software needs is unknown.
- When a session ends (timeout, new login, shutdown) the radio gets `TX0;` as a safety measure.
- After a failed login, further logins from that IP are ignored for 1 s.

Phase 3 (RX audio and scope):

- **Audio** comes from ALSA via `arecord` on the `plughw` device, which converts the codec's rate to
  16 kHz stereo S16LE, so no resampling in Python. The device clock paces the 10 ms packets. For
  testing there are a test-tone source and a WAV-file source. `arecord` is restarted if it exits
  (radio off, codec gone).
- **Scope** comes from one of two sources. `esp32` (FTDX10/FTDX101) reads the ESP32 ACC bridge's
  USB packets in a thread, resynchronises on garbage, drops cut-short frames, reconnects when the
  board is unplugged; `piscu-acc-dump` checks the board. `ft4222` (FT-710) reads the FT4222 with
  FTDI's LibFT4222 through `ctypes`; **untested on hardware**, checked with `piscu-scope-dump`.
  Both are rate-limited to 25 frames/s.
- **Scope conversion**: frames are forwarded unchanged. The ACC frame layout (section 2) matches
  what the protocol spec saw on the network, so this is no longer just a guess, but still to
  confirm against a real SCU-LAN10. `scope.transform = "invert"` exists in case it is wrong.
- Audio and scope sources run all the time; packets are only sent once the client has initialised
  that port. Audio `frame_seq` starts at 0 per session.

Phase 4, software part (PTT safety and TX audio; tested with the simulated radio only):

- **PTT safety** (`server/ptt.py`) tracks `TX1;` and `MX1;` from the client. It unkeys after
  `safety.max_tx_seconds` (180 s), after `safety.link_timeout` (2.5 s) without packets, and when the
  session ends. After a forced stop the client must unkey before it can key again.
- **Confirmation**: every stop, also the client's own `TX0;`, is repeated each second with a `TX;`
  query until the radio answers `TX0` or `TX2`. This covers a USB cable that drops out during TX.
  The same runs at startup, in case a crashed daemon left the radio keyed.
- Client CAT text is passed on in whole commands only, so a half command cannot hide a `TX1;` or
  corrupt a safety `TX0;`.
- **Not covered**: transmissions started another way (CW keyer `KY`, voice memory, tuner, the
  radio's own VOX), and a Pi that hangs completely. The latter needs the hardware watchdog.
- **TX audio** is played with `aplay`, one process per transmission, with ALSA's buffer as jitter
  buffer (`audio.tx_buffer_ms`, 100 ms). It is only played while the client has the radio keyed.
  At key-up the audio still in the buffer is cut off rather than delaying `TX0;`.
- **TX packet format** (`UNVERIFIED`): `[sid, 0,0,0]` + the 664-byte RX layout, as ftdx-scu-client
  sends it. The server only relies on the total length and uses the last 640 bytes as PCM.

Still open:

- Pausing the scope during TX (the FT-710 write-up says frames are garbled while
  transmitting; what the ACC stream does during TX is not known yet); both sources have a `paused`
  hook for phase 4.

## 8. Open questions and risks

1. **Scope source per radio.** FTDX10/FTDX101: ACC socket via ESP32-S3, proven by others. FT-710:
   internal FT4222 over USB (also on the ACC socket? unknown). Does the FTDX10/FTDX101 have an
   FT4222 at all? Probably not, since the SCU-LAN10 uses the ACC cable.
2. **Forwarding the scope frame unchanged.** Supported by the frame layout (section 2); confirm by
   comparing `piscu-acc-dump --out` with `piscu-client --scope-dump` against a real SCU-LAN10. What
   the frame holds during TX is unknown.
3. **Unexplained bytes in the handshake** (`01 25 01 3F 51` in the auth reply; the FTDX10 gave
   `…EA`; `51 C3 96` in the follow-up step). A server must send these back; for now hardcode the
   observed values per radio type.
4. **TX audio**: the 668-byte body is the session prefix plus an RX-shaped body according to
   ftdx-scu-client, whose authors have not verified the inner header either. Confirm with a capture
   of the Yaesu software with PTT active (`piscu-decode` shows the inner header). Also check that
   it keys with `TX1;`/`MX1;`: audio is ignored otherwise.
5. **Power-on**: probably ACC pin 1 (POWER ON); what level or pulse it needs is not measured yet.
   Alternative: the CAT route (`PS1;` preceded by a wake-up byte). Whether the real SCU-LAN10
   answers the heartbeat with `alive\0` or something else is unknown; the echo works.
6. **Latency**: the Yaesu software uses 200 ms send and 100 ms receive buffers. Jitter on the Pi
   side must stay within that: pin USB audio and networking to a dedicated CPU core.
7. **Security**: the protocol has no real encryption. Advice in the README: only expose it through
   a VPN (WireGuard on the Pi), never as an open port on the internet.
8. **Legal**: ship no Yaesu firmware or software; interoperability only. Use trademarks
   descriptively only.
9. **Licensing**: remote transmitting falls under the rules of your licence (in the Netherlands:
   the RDI conditions for remote operation). That is the user's responsibility.

## 9. Operating system on the Pi

### What the software needs from Linux

| Need | Why | Provided by |
|---|---|---|
| `cp210x` kernel driver | CAT serial port (CP2105) | standard kernel module |
| `snd-usb-audio` + ALSA | RX/TX audio from the radio's USB codec | standard kernel module, `libasound2` |
| `cdc_acm` kernel driver | scope via the ESP32-S3 bridge (FTDX10/FTDX101) | standard kernel module |
| libusb / FTDI `libft4222` (arm64, **glibc**) | scope via the FT4222 (FT-710 only) | FTDI's binary library; it is built for glibc |
| Python ≥ 3.11 | the daemon (`tomllib`, asyncio) | distribution package |
| Ethernet, DHCP or static IP | the network side | standard |
| WireGuard | safe remote access | kernel module + `wireguard-tools` |
| Read-only root | survive power cuts in the shack | overlayfs |
| SSH (optional) | maintenance | `openssh-server` |

Not needed: desktop, Wi-Fi, Bluetooth, HDMI/GPU, printing, a real-time kernel (the client already
buffers 100–200 ms of audio).

The glibc requirement for `libft4222` rules out musl-based systems such as Alpine for the FT-710,
unless the scope is read with an own libusb implementation. With the ESP32 bridge it does not matter.

### Options

| Option | Size | Pros | Cons |
|---|---|---|---|
| **Raspberry Pi OS Lite, 64-bit** (Debian 13 base) | ~0.5 GB | Official, all Pi hardware works, `apt`, Python 3.13, read-only overlay switch in `raspi-config`, easy for others to reproduce | Bigger than needed; services to switch off |
| DietPi | ~0.4 GB | Debian-compatible but slimmer, good defaults | Extra layer of tooling; smaller community |
| **Buildroot** (own image) | 50–100 MB | Small, boots in seconds, read-only by design (squashfs), only what we need, A/B updates possible | Everything has to be packaged by us (Python, pyserial, `libft4222`); no `apt`; more maintenance |
| Yocto | small | Industrial grade | Much too heavy for this project |
| Alpine (diskless) | ~50 MB | Small, runs from RAM | musl: `libft4222` does not work |

### Advice

1. **Phases 0–4: Raspberry Pi OS Lite 64-bit.** Fastest way to get going; hardware questions
   (FT4222, audio codec, serial port) are answered on a standard system first.
   Slim it down:
   - disable Wi-Fi and Bluetooth (`dtoverlay=disable-wifi`, `dtoverlay=disable-bt`), HDMI and the
     audio jack (`dtparam=audio=off`);
   - remove or mask unneeded services (`ModemManager`, `triggerhappy`, `cups`, `avahi-daemon` if
     not used);
   - run `piscu-lan` as a systemd service under its own user, member of `dialout`, `audio` and
     `plugdev`, with udev rules for the ESP32-S3 (`303a:1001`, a fixed name such as
     `/dev/piscu-acc`) and the FT4222 (`0403:601c`);
   - turn on the overlay file system (`raspi-config` → Performance → Overlay File System) once it
     works, so the SD card is read-only.
2. **Phase 5 (optional): Buildroot image** for a real appliance: flash, plug in, done. Only worth
   it once the software has settled, because every dependency then has to be packaged.

Either way the configuration (`/etc/piscu-lan.toml`) should live on a small writable partition, so
settings survive while the root stays read-only.

## 10. Needed to get started

- Raspberry Pi 4 or 5, SD card, 13.8 → 5 V converter
- USB A-B cable
- FTDX10/FTDX101: ESP32-S3 DevKitC-1, 13-pin DIN plug, 470 Ω resistors (see section 4)
- The radio with the latest firmware
- A Windows PC with the Yaesu SCU-LAN10 software (free download) as test client
- Wireshark
- Ideally access to a real SCU-LAN10 for captures (borrowing one from a club member is enough)

## 11. Sources

- Protocol specification (MIT): https://github.com/greenclock/sculan10-protocol
- Rust client with scope decoder: https://github.com/greenclock/ftdx-scu-client
- FT-710 scope via FT4222 over USB: https://www.vlsc.net/blog/ft710-usb-remote-control/
- FT-710 scope data path and menu EX030126: https://github.com/Reid-n0rc/n1mm-scope-bridge/issues/109
- FTDX10 test results over LAN: https://github.com/Waffleslop/POTACAT/issues/143
- Yaesu SCU-LAN10 installation manual:
  https://www.yaesu.com/Files/4CB893D7-1018-01AF-FA97E9E9AD48B50C/SCU-LAN10_Installation_Manual_ENG_2503-E.pdf
- wfview (GPL, contains FT4222 code for the FT-710): https://github.com/m0vse/wfview
- Scope from the ACC socket, ESP32-S3, measurements and frame layout (GPL-3.0):
  https://github.com/mm5agm/Yaesu_ACC_Spectrum
- The first ESP32-S3 ACC reader for the FTDX10 (MIT): https://github.com/SLTPLAN/FTDX10_WF_HUB
- FTDX10 network remote on an ESP32-S3: https://github.com/Eugen68/FTDX10_FTX-1_Network_Remote
- Pi 5 RP1 as SPI slave, status: https://forums.raspberrypi.com/viewtopic.php?t=393684
