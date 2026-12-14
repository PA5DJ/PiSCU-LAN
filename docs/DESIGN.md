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

The SCU-LAN10 is essentially a small USB host with a network port:

```
 Radio (FTDX10 / FTDX101 / FT-710)                  SCU-LAN10                    PC
 ┌────────────────────────────────┐  USB A-B   ┌─────────────┐   UDP 50000-3  ┌──────────────┐
 │ CP2105 dual UART  → CAT        │───────────►│ USB host    │◄──────────────►│ Yaesu remote │
 │ C-Media codec     → RX/TX audio│            │ + protocol  │   (Ethernet)   │ software     │
 │ FT4222H (SPI)     → scope data │            │             │                └──────────────┘
 │ ACC (13-pin DIN)  ─────────────┼───────────►│ power / on  │
 └────────────────────────────────┘            └─────────────┘
```

Key facts (sources at the end):

| Part | Details |
|---|---|
| CAT | CP2105, "Enhanced COM Port", 38400 baud 8N1 (the manual mentions both 38400 and 115200: verify) |
| Audio | USB audio codec inside the radio. Menu: MOD SOURCE = REAR/USB, VOX SELECT = DATA/USB |
| Scope | FTDI **FT4222H** USB-to-SPI bridge inside the radio, VID:PID `0403:601c`. Only appears when menu **SCU-LAN10 = ON** (FT-710: EX030126) |
| Scope frame (USB) | 4096 bytes per frame, ~30 fps, SPI mode 3, ~375 kHz. Values inverted. Layout not yet settled (850 bins per receiver according to one source) |
| ACC cable | 13-pin DIN. The SCU-LAN10 starts as soon as the radio gets main power, so probably 13.8 V via ACC. The FT-710 needs an external supply (E-DC-6). Function of the other pins: **unknown** |
| Network | Factory IP 192.168.49.1, user/password `defaultuser`, UDP 50000–50003 (configurable 49990–50009) |
| Remote power-on | The software switches a radio that is off on automatically. Whether that goes via CAT (`PS1;`) or an ACC pin: **unknown** |

### Conclusion for the scope

The scope data leaves the radio **digitally over USB** (FT4222), not as an analog signal. As a USB
host, a Raspberry Pi can read it directly with FTDI's `libft4222` (ARM builds exist). An ESP32 is
therefore not needed for this; see section 5 for where an ESP32 *is* useful.

## 3. The network protocol (summary)

Based on the reverse-engineered `sculan10-protocol` specification (MIT licence, compatible with
this repo's GPL-3.0). Everything is UDP, no TCP.

| Port | Channel | Channel ID | Content |
|---|---|---|---|
| 50000 | CTRL | 0xFC | login, setup, keepalives |
| 50001 | CAT | 0xFD | Yaesu CAT text (`FA;` → `FA007074000;`), plus unsolicited meters `RM1…RM6` |
| 50002 | AUDIO | 0xFE | RX: 16 kHz, 16-bit, stereo PCM, 10 ms per packet (~100/s). TX: format still unknown |
| 50003 | SCOPE | 0xFA | 4096 bytes per packet, ~25/s, one sweep line per packet |

Framing: `5A 5A` + length (LE) + `00 01` + 8-byte header (XORed with a per-packet key) + body
(XORed with the key and a fixed table). This is obfuscation, not encryption: no real security.

Session: 5 keepalives → auth (username/password, 33 bytes each) → reply with session ID →
setup per channel → keepalives every second. If the keepalives stop, the session is gone.

What the emulator must do as a **server** is the mirror image of what the existing clients do. The
hard parts are the values the spec does not explain yet (see section 8).

## 4. Hardware

### Base variant (recommended): Raspberry Pi only

| Part | Choice | Note |
|---|---|---|
| Computer | Raspberry Pi 4 (2 GB) or Pi 5 | A Pi 3B+ probably works too, but USB and Ethernet share one bus there |
| Network | Built-in Ethernet | No Wi-Fi for the audio |
| Radio | USB A-B cable to the radio | Carries CAT, audio and scope |
| Power | 13.8 V → 5 V/3 A step-down (e.g. 5 V 5 A buck) | Preferably fused, with ferrite. Pi 5: 5 V 5 A |
| Storage | SD card with read-only root (overlayfs) | Survives power loss |
| Enclosure | Metal, grounded | RF in the shack |

### Extension: power and safety via ACC (phase 4)

A small board on the GPIO header:

- optocoupler or MOSFET to the ACC/power-on line (only after the pinout has been measured)
- voltage divider (13.8 V → 3.3 V) to sense whether the radio has power
- hardware watchdog on PTT: if the Pi stalls, the transmitter is released after x seconds

### Variant with an ESP32

See section 5. Only build this if phase 0/1 shows the Pi cannot read the FT4222 reliably, or if you
want the extra functions listed there.

## 5. The role of an ESP32: an honest trade-off

The original idea was an ESP32 for the scope signal. Since the scope already leaves the radio
digitally over USB, there are three options:

| Option | What the ESP32 does | Pros | Cons |
|---|---|---|---|
| A. No ESP32 | Pi reads the FT4222 via `libft4222` | Simplest, one device, one cable to the radio | `libft4222` is closed source (free, also for ARM) |
| B. ESP32-S3 as scope reader | USB host to the FT4222, forwards frames to the Pi over SPI/UART/UDP | Offloads the Pi, no FTDI library on the Pi | The radio has only one USB port with an internal hub: the Pi and the ESP32 cannot both be on the same USB cable. You would have to write an FT4222 driver for the ESP-IDF USB host yourself |
| C. ESP32 as helper | GPIO work: power-on via ACC, PTT watchdog, status LEDs, small display with a scope preview (data from the Pi via UDP) | Useful, independent of the Pi, keeps working if Linux hangs | Extra firmware to maintain |

**Recommendation:** start with A. Design the scope module with a fixed interface (a `ScopeSource`
that delivers 4096-byte frames), so an ESP32 source (B) or a test file can be plugged in later
without changing anything else. C is a nice extension for phase 4.

## 6. Software architecture (on the Pi)

Language: Python 3.11+ with `asyncio`. The data streams are small (audio ~64 kB/s, scope
~100 kB/s), which Python handles easily on a Pi 4. Should latency become a problem, the audio path
can move to Rust/C later.

```mermaid
flowchart LR
  subgraph Radio
    CP[CP2105 CAT]
    AC[USB audio codec]
    FT[FT4222 scope]
  end
  subgraph Pi["Raspberry Pi: piscu-lan daemon"]
    CATB[cat_bridge<br/>serial port, queue, polling]
    AUD[audio_bridge<br/>ALSA 48k ↔ 16k, jitter buffer]
    SCO[scope_source<br/>libft4222 → frames]
    PROT[sculan_server<br/>UDP 50000-50003, sessions]
    WEB[web UI + config]
    RIG[rigctld / virtual COM<br/>optional]
    SAFE[safety<br/>PTT timeout, session loss → RX]
  end
  CP <--> CATB
  AC <--> AUD
  FT --> SCO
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
| `scope_source` | Read the FT4222, convert frames to the network format (4096 bytes, ~25/s) |
| `safety` | PTT off on session loss, maximum TX time, PTT off at startup |
| `web` | Status, IP/port/account settings, logs, live scope in the browser |
| `tools/` | Packet sniffer/decoder for Wireshark captures, scope frame dumper |

Configuration in one file (`/etc/piscu-lan.toml`): radio type, serial port, audio device, UDP base
port, accounts (store passwords hashed, even though they cross the wire almost in the clear).

## 7. Phases

| Phase | Goal | Done when |
|---|---|---|
| 0. Research | Radio on the Pi, `lsusb`, menu SCU-LAN10 = ON. Do the FTDX10/FTDX101 expose an FT4222 too? Capture traffic from a real SCU-LAN10 (if one is available or can be borrowed) | `0403:601c` seen and raw scope frames saved |
| 1. Protocol library | `protocol/` with tests against the example packets from the spec | Decode/encode matches all examples |
| 2. CAT over LAN | Server with login + CAT channel. FT-Control / Yaesu software can log in and control frequency/mode | Frequency changes from the PC |
| 3. RX audio and scope | Audio and scope channels | Receive audio audible, scope visible in the Yaesu software |
| 4. TX audio and safety | Pin down the TX packet format, PTT watchdog, ACC power-on (optionally ESP32 helper) | Safe remote transmitting, remote power on/off |
| 5. Finishing | Web UI, rigctld, read-only image, install script, documentation | Flash the image and it works |

Status (December 2026): phase 1 done. Phases 2 and 3 work against simulated sources (radio, audio,
scope) and the project's own test client (`piscu-client`); still to verify with a real radio and
with the Yaesu software or FT-Control. Phase 0 still needs the radio on a Pi.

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
- **Scope** is read from the FT4222 with FTDI's LibFT4222 through `ctypes`, in a thread, rate-limited
  to 25 frames/s. This part is **untested on hardware**; `piscu-scope-dump` (phase 0 tool) reads
  frames directly and prints what it sees.
- **Scope conversion hypothesis** (`UNVERIFIED`): the SCU-LAN10 forwards the USB frame unchanged.
  The USB frame has 2 x 850 bins (1700 bytes) per the FT-710 write-up; on the network the boundary
  marker sits near byte 1700 and clients use `marker // 2 = 850` bins. Both are inverted (0 =
  strong). `scope.transform = "invert"` exists in case the polarity differs.
- Audio and scope sources run all the time; packets are only sent once the client has initialised
  that port. Audio `frame_seq` starts at 0 per session.
- Not yet: pausing the scope during TX (the FT-710 write-up says frames are garbled while
  transmitting); the hook (`FT4222Scope.paused`) is there for phase 4.

## 8. Open questions and risks

1. **Do the FTDX10/FTDX101 support the USB scope (FT4222) the same way as the FT-710?**
   Probably (the SCU-LAN10 has no other channel for scope data), but not confirmed. This is the
   first go/no-go test.
2. **Converting the USB scope frame → network scope frame.** Both are 4096 bytes and inverted, but
   the layout (850 bins, markers, metadata) differs between sources. Working hypothesis: the unit
   forwards the USB frame unchanged (see phase 3 above). Check by comparing `piscu-scope-dump`
   output on the Pi with `piscu-client --scope-dump` against a real SCU-LAN10.
3. **Unexplained bytes in the handshake** (`01 25 01 3F 51` in the auth reply; the FTDX10 gave
   `…EA`; `51 C3 96` in the follow-up step). A server must send these back; for now hardcode the
   observed values per radio type.
4. **TX audio**: the format (668-byte body) is not documented yet. Needs a capture with PTT active.
5. **ACC pinout and power-on**: measure with a multimeter while a real SCU-LAN10 is connected, or
   try the CAT route (`PS1;` preceded by a wake-up byte).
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
| libusb / FTDI `libft4222` (arm64, **glibc**) | scope via the FT4222 | FTDI's binary library; it is built for glibc |
| Python ≥ 3.11 | the daemon (`tomllib`, asyncio) | distribution package |
| Ethernet, DHCP or static IP | the network side | standard |
| WireGuard | safe remote access | kernel module + `wireguard-tools` |
| Read-only root | survive power cuts in the shack | overlayfs |
| SSH (optional) | maintenance | `openssh-server` |

Not needed: desktop, Wi-Fi, Bluetooth, HDMI/GPU, printing, a real-time kernel (the client already
buffers 100–200 ms of audio).

The glibc requirement for `libft4222` rules out musl-based systems such as Alpine, unless the scope
is read with an own libusb implementation (or by an ESP32, see section 5).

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
     `plugdev`, with a udev rule for the FT4222 (`0403:601c`);
   - turn on the overlay file system (`raspi-config` → Performance → Overlay File System) once it
     works, so the SD card is read-only.
2. **Phase 5 (optional): Buildroot image** for a real appliance: flash, plug in, done. Only worth
   it once the software has settled, because every dependency then has to be packaged.

Either way the configuration (`/etc/piscu-lan.toml`) should live on a small writable partition, so
settings survive while the root stays read-only.

## 10. Needed to get started

- Raspberry Pi 4 or 5, SD card, 13.8 → 5 V converter
- USB A-B cable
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
