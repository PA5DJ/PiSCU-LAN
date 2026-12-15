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
| CAT | CP2105, "Enhanced COM Port", 38400 baud 8N1, the maximum (the manual also mentions 115200, which is wrong) |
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
| 3 | DATA 1 | in (probably) | `ACC_MISO` in the radio's schematic, so data into the radio. No data seen on it; the scope works without | No |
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

Linux itself cannot follow a 2 MHz clock, but the PIO hardware of a Raspberry Pi 5 can (section 5).
On the FT-710 the Pi reads the internal FT4222 over USB.

## 3. The network protocol (summary)

Based on the reverse-engineered `sculan10-protocol` specification (MIT licence, compatible with
this repo's GPL-3.0). Everything is UDP, no TCP.

| Port | Channel | Channel ID | Content |
|---|---|---|---|
| 50000 | CTRL | 0xFC | login, setup, keepalives |
| 50001 | CAT | 0xFD | Yaesu CAT text (`FA;` → `FA007074000;`), plus unsolicited `RM0` meters. Every reply is sent twice |
| 50002 | AUDIO | 0xFE | RX: 16 kHz, 16-bit, stereo PCM, 10 ms per packet (~100/s). TX: 4-byte session prefix + the same shape, every packet sent twice. "Audio open" (28 bytes) chooses format and buffers |
| 50003 | SCOPE | 0xFA | 4096 bytes per packet, ~25/s, one sweep line per packet |

Framing: `5A 5A` + length (LE) + `00 01` + 8-byte header (XORed with a per-packet key) + body
(XORed with the key and a fixed table). This is obfuscation, not encryption: no real security.

Session: 5 keepalives → auth (username/password, 33 bytes each) → reply with session ID →
setup per channel → keepalives every second. If the keepalives stop, the session is gone.

What the emulator must do as a **server** is the mirror image of what the existing clients do. The
hard parts are the values the spec does not explain yet (see section 8).

### What the radio's USB cable offers

| USB device | Use |
|---|---|
| Audio interface | RX audio to the network, TX audio from the network |
| CP2105 "Enhanced" port (USB interface 0) | CAT: a tunnel, commands are passed on without translation |
| CP2105 "Standard" port (USB interface 1) | PTT/keying with RTS and DTR. Not used and never opened: opening a serial port raises those lines and can key the transmitter |

`detect.py` finds the Enhanced port by its USB name and the audio interface as the only USB sound
card. It never falls back to the Standard port, and refuses to guess between several devices.

## 4. Hardware

### FTDX10 / FTDX101

| Part | Choice | Note |
|---|---|---|
| Computer | Raspberry Pi 5 | Required: only its RP1 chip has the PIO that reads the scope |
| Network | Built-in Ethernet, Wi-Fi as a spare | The cable is better for the audio |
| Radio, CAT + audio | USB A-B cable to the radio | |
| Radio, scope | ACC socket to the Pi's GPIO header | See the wiring below |
| Power | 13.8 V → 5 V 5 A step-down | Preferably fused, with ferrite |
| Storage | SD card | Read-only root (overlayfs) later |
| Enclosure | Metal, grounded | RF in the shack |

| Signal | Radio, ACC (13-pin DIN) | Pi 5 header |
|---|---|---|
| DATA2 | 4 | pin 16 (GPIO 23), through 470 Ω |
| CS | 6 | pin 18 (GPIO 24), through 470 Ω |
| CLOCK | 5 | pin 22 (GPIO 25), through 470 Ω |
| GND | 2 | pin 20 |
| Heartbeat | 12 to 11 | not to the Pi: a link through 470 Ω |

Connect nothing else. The Pi's GPIO takes 3.3 V at most. The Yaesu_ACC_Spectrum project connects
these lines to a 3.3 V ESP32 in the same way, so they should be 3.3 V; measure them before
connecting a Pi all the same. `scope.gpio` moves the three signals to other, consecutive GPIOs.

### FT-710

USB cable only: the scope comes from the radio's FT4222.

### Extension: power and safety via ACC (phase 4)

A small board on the GPIO header:

- optocoupler or MOSFET to ACC pin 1 (POWER ON), after checking what the line expects
- voltage divider (13.8 V → 3.3 V) to sense whether the radio has power
- hardware watchdog on PTT: if the Pi stalls, the transmitter is released after x seconds (the
  software part, restarting the Pi, is done: section 7)
- optionally the heartbeat answered by the Pi's UART (GPIO14/15) instead of the wire link, so the
  Pi can switch the scope stream off

## 5. Reading the scope with the Pi 5's PIO

On the FTDX10 and FTDX101 the radio is the SPI master on the ACC socket: it drives the ~2 MHz
clock and sends a 4096-byte frame 25 times a second. The reader must be an SPI **slave**. Linux
cannot do that in software, and a Pi 4 has no usable hardware for it. The Pi 5's RP1 chip has a PIO
block like the Raspberry Pi Pico: small programs that sample the lines in hardware.

```
ACC ──470 Ω──► GPIO 23-25 ──► PIO program ──DMA──► piscu-acc-pio ──pipe──► piscu-lan
```

- `native/piscu-acc-pio.c` holds the PIO program (24 instructions) and uses Raspberry Pi's piolib.
  It writes complete frames to stdout. `scope/acc_pio.py` runs it and restarts it when it stops.
- **Always in step**: a frame starts when CS goes low after having been high. If CS rises early, the
  PIO program fills the frame with zeros and marks it as short, so each DMA transfer is as long as one
  frame and a disturbance costs one frame. The helper drops the short ones.
- **Time between frames**: CS is high for only 3.45 ms (measured by Yaesu_ACC_Spectrum) and the FIFO
  holds another 0.5 ms, so the next read must start within about 4 ms. The helper therefore runs with
  real-time priority (`LimitRTPRIO` in the service). Too late costs one frame.
- **DMA size**: the driver moves 8 words at a time, so a transfer is 1024 data words plus 8 status
  words.
- **Radio off**: piolib ends the program when a read gets no data for a second. So the helper first
  waits until words arrive, and only then starts reading.

| Checked | How |
|---|---|
| The PIO instructions | `tests/test_acc_pio.py` runs the words from the C file on a simulated signal with real FTDX10 frames: whole frames, cut frames, starting halfway, lines low |
| The instruction codes | Compared with Adafruit's pioasm |
| The C program | Compiled for arm64 against piolib; its loop run with a stand-in for piolib |
| The helper's loop | `tests/test_acc_pio.py` compiles it with a stand-in for piolib, also with old words in front |
| On a real Pi 5 with an FTDX10 | December 2026: wiring, levels and timing are right, no clock pulse is lost. DMA began with 8 old words, so each transfer was 32 bytes out of step and every good frame was refused; the helper now finds the frames itself |
| **Not yet** | The corrected helper on a real Pi 5 |

The Pi 5 also has a real SPI slave (RP1 SPI4), but its driver is only in Raspberry Pi's kernel
branches 6.19 and later (checked December 2026). That is the alternative on the same hardware if
PIO disappoints.

## 6. Software architecture (on the Pi)

Language: Python 3.11+ with `asyncio`. The data streams are small (audio ~64 kB/s, scope
~100 kB/s), which Python handles easily on a Pi 4. Should latency become a problem, the audio path
can move to Rust/C later.

```mermaid
flowchart LR
  subgraph Radio
    CP[CP2105 CAT]
    AC[USB audio codec]
    ACC[ACC SPI scope]
  end
  subgraph Pi["Raspberry Pi: piscu-lan daemon"]
    CATB[cat_bridge<br/>serial port, queue, polling]
    AUD[audio_bridge<br/>ALSA 48k ↔ 16k, jitter buffer]
    SCO[scope_source<br/>PIO or FT4222 → frames]
    PROT[sculan_server<br/>UDP 50000-50003, sessions]
    WEB[web UI + config]
    SAFE[safety<br/>PTT timeout, session loss → RX]
  end
  CP <--> CATB
  AC <--> AUD
  ACC --> SCO
  CATB <--> PROT
  AUD <--> PROT
  SCO --> PROT
  PROT --> SAFE --> CATB
  WEB --- PROT
  PROT <-->|UDP| PC[Yaesu remote software / FT-Control]
```

Modules:

| Module | Job |
|---|---|
| `protocol/` | Framing, XOR header and body, encode/decode. Pure, no I/O, fully unit-tested against recorded packets |
| `sculan_server` | Four UDP sockets, handshake, session management (one client at a time), keepalive timeouts |
| `cat_bridge` | Serial port to the radio. One queue, so the network client and polling don't interfere. Forwards `RM` meter values periodically |
| `audio_bridge` | ALSA capture from the radio codec → resample to 16 kHz → 10 ms packets. TX: the reverse, with a jitter buffer |
| `scope_source` | Read frames from the ACC socket through the PIO (FTDX10/FTDX101) or the FT4222 (FT-710); forward them unchanged (4096 bytes, ~25/s) |
| `safety` | PTT off on session loss, maximum TX time, PTT off at startup |
| `web` | Installation wizard, status, scope, settings, network, users, log, update |
| `tools/` | Packet sniffer/decoder for Wireshark captures, scope frame dumper |

Configuration in one file (`/etc/piscu-lan/piscu-lan.toml`): radio type, serial port, audio device, UDP base
port, accounts (store passwords hashed, even though they cross the wire almost in the clear).

## 7. Phases

| Phase | Goal | Done when |
|---|---|---|
| 0. Research | Radio on the Pi, `lsusb`. ACC socket on the GPIO header, `piscu-acc-dump` shows frames. Capture traffic from a real SCU-LAN10 (if one is available or can be borrowed) | Raw scope frames saved |
| 1. Protocol library | `protocol/` with tests against the example packets from the spec | Decode/encode matches all examples |
| 2. CAT over LAN | Server with login + CAT channel. FT-Control / Yaesu software can log in and control frequency/mode | Frequency changes from the PC |
| 3. RX audio and scope | Audio and scope channels | Receive audio audible, scope visible in the Yaesu software |
| 4. TX audio and safety | Pin down the TX packet format, PTT watchdog, ACC power-on | Safe remote transmitting, remote power on/off |
| 5. Finishing | Web UI, read-only image, install script, documentation | Flash the image and it works |

Status (December 2026): phase 1 done. Phases 2 and 3 work against simulated sources (radio, audio,
scope) and the project's own test client (`piscu-client`); still to verify with a real radio and
with the Yaesu software or FT-Control. The PIO program is tested in simulation with real
FTDX10 frames from the Yaesu_ACC_Spectrum project. Phase 0 still needs the radio on a Pi.

Choices made in phase 2 where the spec is silent (marked `UNVERIFIED` in the code):

- Setup acks echo the channel id of the request.
- Meters are polled (`cat.poll_commands`, default `RM0;`) and forwarded like the real unit's
  unsolicited `RM0` frames (which it sends only when the value changes).
- When a session ends (timeout, new login, shutdown) the radio gets `TX0;` as a safety measure.
- After a failed login, further logins from that IP are ignored for 1 s.

Captured with Yaesu's own software and a real SCU-LAN10 (December 2026, FTDX10, two sessions;
`tests/test_yaesu_software.py`):

- Right after the login the software uploads a file on the CTRL channel (type DATA): a request
  `putfile catcmd_table`, answered with `Ready`; then the file in one chunk, answered with an ack
  and `Receive`. Without these answers it stops and logs in again. ShackAssistant and the protocol
  specification do not have this step.
- `catcmd_table` lists CAT answers with binary data as `length,prefix length,prefix` (`16,3,SPM`).
  Such an answer may contain a `;`, so the CAT stream is split by length there, and CAT text is
  latin-1 to keep every byte.
- The unit acks keepalives on the data ports too, with four zero bytes (CTRL: one). The software
  sends none on the audio port.
- The unit sends every CAT and audio packet twice, with the same contents; scope packets once.
- Message type `0x00` is a disconnect, acked with `0x80`. Its body is `01`, the session id and zeros.
- The unit sends an audio packet every 10 ms. `arecord` gives 125 ms at once by default, which
  overruns the default client buffer of 100 ms, so it runs with a 10 ms period.
- The software sends `PS1;` at the login. That switches on an FTDX10 through the Pi too.
- With the radio off for a while the unit's CAT keepalive ack starts with 1 instead of 0. Not copied.
- Packet numbers of the software jump back and forth, so they say nothing about the order. In audio
  the frame number (16 bits) does count up.
- RX audio has a 1 at header byte 8, and buffers 2000/1000 although the client asked 2000/2000.
- The last capability byte was `0B` on this unit. Not captured yet: transmitting.

Phase 3 (RX audio and scope):

- **Audio** comes from ALSA via `arecord` on the `plughw` device, which converts the codec's rate to
  16 kHz stereo S16LE, so no resampling in Python. The device clock paces the 10 ms packets. For
  testing there are a test-tone source and a WAV-file source. `arecord` is restarted if it exits
  (radio off, codec gone).
- **Scope** comes from one of two sources. `acc` (FTDX10/FTDX101) reads the ACC socket with the
  Pi 5's PIO (section 5); `piscu-acc-dump` checks the wiring. `ft4222` (FT-710) reads the FT4222 with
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
  radio's own VOX).
- **Watchdogs**: the daemon gives systemd a sign of life from its event loop. Without one for 10 s,
  systemd kills and restarts it, and the start unkeys the radio. If the whole Pi hangs, its hardware
  watchdog restarts it after 15 s; the radio is unkeyed only once it has started again. Meanwhile,
  and if the Pi stays dead, only the radio's own TX TIME OUT TIMER ends the transmission, so set that
  too (the wizard says so). A circuit that releases PTT by itself is still an option (section 4).
- **TX audio** is a transparent stream, always on while a client is connected, like RX audio. It is
  not tied to PTT: CAT and the radio's own settings decide what happens to it. With the radio's VOX
  on, it can key the transmitter.
- It is played with one long-running `aplay`, with ALSA's buffer as jitter buffer
  (`audio.tx_buffer_ms`, 200 ms). Behind a small pipe (128 ms) packets are dropped, so the delay
  stays bounded when the PC's and the radio's sound clocks drift apart.
- **Formats** (`audio/formats.py`): after the handshake the client sends an "audio open" packet with
  the codec (1 PCM, 3 µ-law), the sample rate and its send/receive buffers in 0.1 ms. All four
  choices work; for µ-law 16 kHz the unit sends PCM, as RemoteShareManaged found.
- **Copies**: clients send each audio packet twice, with different packet numbers but the same
  contents. The second is dropped; playing both would double the audio.
- **TX packet format**: `[sid, 0,0,0]` + the RX layout, confirmed by three clients
  (RemoteShareManaged, ftdx-scu-client, ShackAssistant). Not yet compared with a capture.
- **Interoperability**: ShackAssistant's own LAN code (`ScuSession`, `ScuAudio`) was run against
  the server with simulated sources: login, CAT, scope and audio both ways in all four formats.

Phase 5:

- **Installer** (`deploy/install.sh`): one command from GitHub, or already done in the SD card image. It installs the packages, the
  program, the PIO helper (compiled on the Pi), a systemd service under its own user, and udev rules
  that keep ModemManager off the radio's serial ports. **Not yet run on a Pi.**
- **Web interface** (`web/`, port 80, standard library only). As long as there is no account it shows
  the installation wizard and the UDP server does not run, so a new Pi never answers to the factory
  login. The wizard asks for the setup code that the installer prints. It finds the radio's model
  and baud rate with `ID;`, shows the wiring, and sets the login.
- The login is the same for the remote software and the web interface. Settings take effect at once;
  the file is rewritten without comments, unknown settings are kept.
- **Network settings** (`network.py`): through NetworkManager's `nmcli`, allowed for the service's user
  by a polkit rule. DHCP is the default; a real SCU-LAN10 has 192.168.49.1 and no DHCP. A change to a
  connection in use is made under a NetworkManager checkpoint of 180 s: NetworkManager itself goes
  back if nobody confirms, also when this program has stopped. The Wi-Fi country needs root, so a
  systemd unit sets it on request. Wi-Fi passwords are on `nmcli`'s command line for a moment,
  visible to other programs on the Pi. No 802.1X, no IPv6 settings, no own access point.
- **Users**: limits of 4 to 32 and 10 to 32 characters as in Yaesu's setting tool, which allows two
  accounts; here ten. The last one cannot be removed, where the SCU-LAN10 returns to its factory login.
- **Defaults from Yaesu's installation manual** (2310-C): UDP 50000, PCM 16 kHz, buffers 200/100 ms
  and the radio menu list in the wizard. For the CAT rate the manual contradicts itself: the text
  says 38400, the menu line 115200bps. 38400 is the maximum on USB for all four radios,
  so that is the default and the highest choice.
- **Scope in the browser**: spectrum and waterfall of the main receiver, about 10 frames per second,
  also without a client connected. The VFO frequency is shown for the FTDX10 and FTDX101, whose
  frames have it at a known place.
- **Automatic tests** (`.github/workflows/test.yml`): the unit tests on Linux, and the installer on
  a 64-bit ARM machine with systemd, followed by the wizard, a client login, network changes with
  a real NetworkManager, a second install, a hanging daemon and the update button. The radio is simulated there, and the hardware (PIO, USB) is not covered.
- **SD card image** (`deploy/image.sh`, `.github/workflows/image.yml`): the official Raspberry Pi OS
  Lite with the installer run in it, about 580 MB. Before it is kept, a copy is started with
  `systemd-nspawn` (the image's own systemd and programs, not its kernel) and goes through the
  wizard, a client login and Wi-Fi settings. Everybody gets the same image, so it has no setup
  code. Instead the wizard is open for the first 30 minutes after the Pi starts
  (`web.setup_minutes`), so claiming it takes someone who can restart the Pi. It can be published
  as a GitHub release by starting the workflow by hand with a version.
- **Update**: the service has no root rights. The web interface only creates
  `/run/piscu-lan/update`; a systemd path unit then runs the installer from GitHub.
- No `rigctld`: the CAT channel is a plain tunnel, like on the real SCU-LAN10.

Still open:

- Read-only SD card. The overlay file system of `raspi-config` would also throw away the settings
  that the web interface saves, and updates. It needs a small writable partition and changes the way
  the Pi starts, so it has to be developed on a real Pi.
- Pausing the scope during TX (the FT-710 write-up says frames are garbled while
  transmitting; what the ACC stream does during TX is not known yet).

## 8. Open questions and risks

1. **Scope source per radio.** FTDX10/FTDX101: ACC socket through the Pi 5's PIO, to be proven on hardware. FT-710:
   internal FT4222 over USB (also on the ACC socket? unknown). Does the FTDX10/FTDX101 have an
   FT4222 at all? Probably not, since the SCU-LAN10 uses the ACC cable.
2. **Forwarding the scope frame unchanged: confirmed for the FTDX10.** ShackAssistant measured the
   network frames of a real SCU-LAN10: span and mode at byte 0x0BD6, picture centre at 0x0BDA, VFO
   at 0x0BDE, drawn centre at 0x0BE2 and left edge at 0x0BE6 (big-endian Hz). The ACC capture in
   `tests/data` has the same fields at the same places (864.5 kHz, 863 kHz, 863 kHz, 860 kHz). On
   the FTDX101 these fields sit elsewhere. During TX the drawn centre moves to the carrier.
3. **Unexplained bytes in the handshake** (`01 25 01 3F 51` in the auth reply; the FTDX10 gave
   `…EA`; `51 C3 96` in the follow-up step). A server must send these back; for now hardcode the
   observed values per radio type.
4. **TX audio**: layout known (see phase 4), but no capture of it has been compared yet. A real
   SCU-LAN10 with FTDX10 is available, so a capture with PTT active is possible. `piscu-decode`
   shows the header. Also check that the client keys with `TX1;`/`MX1;`: the PTT safety only knows
   those.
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
| `rp1-pio` kernel driver, piolib | scope from the ACC socket (FTDX10/FTDX101) | `/dev/pio0` with current firmware, package `libpio-dev` |
| libusb / FTDI `libft4222` (arm64, **glibc**) | scope via the FT4222 (FT-710 only) | FTDI's binary library; it is built for glibc |
| Python ≥ 3.11 | the daemon (`tomllib`, asyncio) | distribution package |
| Ethernet or Wi-Fi, DHCP or static IP | the network side | NetworkManager, standard |
| WireGuard | safe remote access | kernel module + `wireguard-tools` |
| Read-only root | survive power cuts in the shack | overlayfs |
| SSH (optional) | maintenance | `openssh-server` |

Not needed: desktop, Bluetooth, HDMI/GPU, printing, a real-time kernel (the client already
buffers 100–200 ms of audio).

The glibc requirement for `libft4222` rules out musl-based systems such as Alpine for the FT-710,
unless the scope is read with an own libusb implementation. For the ACC socket it does not matter.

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
   - disable Bluetooth (`dtoverlay=disable-bt`), Wi-Fi if not used (`dtoverlay=disable-wifi`), HDMI and the
     audio jack (`dtparam=audio=off`);
   - remove or mask unneeded services (`ModemManager`, `triggerhappy`, `cups`, `avahi-daemon` if
     not used);
   - run `piscu-lan` as a systemd service under its own user, member of `dialout`, `audio`,
     `plugdev` and `gpio` (the installer does this);
   - turn on the overlay file system (`raspi-config` → Performance → Overlay File System) once it
     works, so the SD card is read-only.
2. **Phase 5 (optional): Buildroot image** for a real appliance: flash, plug in, done. Only worth
   it once the software has settled, because every dependency then has to be packaged.

Either way the configuration (`/etc/piscu-lan/`) should live on a small writable partition, so
settings survive while the root stays read-only.

## 10. Needed to get started

- Raspberry Pi 5, SD card, 13.8 → 5 V converter
- USB A-B cable
- FTDX10/FTDX101: 13-pin DIN plug, 470 Ω resistors (see section 4)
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
- Raspberry Pi's piolib, PIO on the Pi 5 (BSD-3): https://github.com/raspberrypi/utils/tree/master/piolib
- Scope from the ACC socket, measurements and frame layout (GPL-3.0):
  https://github.com/mm5agm/Yaesu_ACC_Spectrum
- The first ESP32-S3 ACC reader for the FTDX10 (MIT): https://github.com/SLTPLAN/FTDX10_WF_HUB
- FTDX10 network remote on an ESP32-S3: https://github.com/Eugen68/FTDX10_FTX-1_Network_Remote
- Pi 5 RP1 as SPI slave, status: https://forums.raspberrypi.com/viewtopic.php?t=393684

## CAT over Bluetooth

`bluetooth.py` registers a Serial Port Profile (SPP) with BlueZ over D-Bus, with the
library dbus-fast. BlueZ hands over every connection as a socket; `ScuLanServer.serve_serial` connects it
to the CAT port through the same PTT guard as the network.

- One client at a time. A login from the network is not answered while Bluetooth is connected, and a
  Bluetooth connection is closed at once while the network is in use.
- Answers to the guard's own `TX;` are not passed on: such a program expects only its own answers.
- `link_timeout` does not apply, as there are no keepalives. The end of the link is what BlueZ reports,
  by default 20 seconds after the radio contact is lost. `max_tx_seconds` does apply.
- Only a device that is paired *and* trusted may connect. PiSCU-LAN makes it trusted after a "yes" in the
  web interface, where the code is shown. Outside the three minutes of pairing the Pi is invisible and
  every pairing request is refused. Devices without a screen pair without a code.
- The service's user is in the group `bluetooth`, which some D-Bus policies for BlueZ ask for.
- Works on a real Pi 5 with an FTDX10 (December 2026). Still to measure: how long it takes before a lost
  link stops a transmission.
