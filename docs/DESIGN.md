# PiSCU-LAN: design of an open SCU-LAN10 replacement

Status: built, and in use with an FTDX10 on a Raspberry Pi 5; rig control also on a Pi Zero 2 W, 3 and 4
(December 2026). Section 7 says what is still to be confirmed on a radio.

## 1. Goal

A Raspberry Pi that behaves on the network exactly like a Yaesu SCU-LAN10, so existing clients
work unchanged:

- Yaesu **SCU-LAN10 Network Remote Control Software** (Windows)
- **FT-Control** and other clients of the open SCU-LAN10 protocol (see sources)

Target radios: FTDX10, FTDX101D/MP, FT-710.

On top of that, since it is a Linux computer anyway:

- a web interface of its own (settings, status, a simple scope in the browser)
- the radio's CAT port over Bluetooth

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
| Remote power on/off | CAT over USB: `PS1;` and `PS0;`. ACC pin 1 (POWER ON) is not used |

### The ACC socket

Pinout, with what the
[Yaesu_ACC_Spectrum](https://github.com/mm5agm/Yaesu_ACC_Spectrum) project (GPL-3.0, ESP32-S3,
FTdx101MP and FTDX10) measured on each line:

| Pin | Name | Direction | Function | Connect? |
|---|---|---|---|---|
| 1 | POWER ON | in | Remote power-on | No: CAT does this |
| 2 | GND | | Ground | Yes |
| 3 | DATA 1 | in (probably) | `ACC_MISO` in the radio's schematic, so data into the radio. No data seen on it; the scope works without | No |
| 4 | DATA 2 | out | SPI data: the scope frames | **Yes** |
| 5 | CLOCK | out | SPI clock, ~2 MHz, idles high | **Yes** |
| 6 | CS | out | SPI chip select, low once per frame, 25 times a second | No: the frames are found without it |
| 7 | 3.3 V | out | Via 1 kΩ | No |
| 8 | 13.8 V | out | Fused supply | No |
| 9 | (PTT) | | | No |
| 10 | (SEND) | | | No |
| 11 | CNT RX | in | Control serial into the radio, 115200 Bd: heartbeat reply | **Yes** (see below) |
| 12 | CNT TX | out | Control serial out of the radio: heartbeat `alive\0` once a second | **Yes** |
| 13 | GND | | Second ground | No |

All logic is 3.3 V. The project puts a 470 Ω resistor in series with every signal line;
here the three lines to the Pi have one.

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
| 1700–1899 | Main AF-FFT; byte 1700 is its DC point: `01` in the FTdx101MP capture, `ff` in all FTDX10 captures. On the FTDX10 0–4000 Hz, 20 Hz a point (the 1 kHz tone of the capture peaks at point 49); the web panel shows it as the passband window |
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

Linux itself cannot follow a 2 MHz clock, but the PIO hardware of a Raspberry Pi 5 can, and so can the audio
port of a Pi 3, 4 or Zero 2 W (section 5).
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

Each of the four ports can be changed in the web interface (`network.base_port`, `cat_port`, `audio_port`,
`scope_port`). A client on `auto` expects the last three right after the first.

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
| Computer | Raspberry Pi 5 | Or a Pi 3, 4 or Zero 2 W: the scope is read with the PIO of the Pi 5's RP1 chip, or the audio port of the others (section 5) |
| Network | Built-in Ethernet, Wi-Fi as a spare | The cable is better for the audio |
| Radio, CAT + audio | USB A-B cable to the radio | |
| Radio, scope | ACC socket to the Pi's GPIO header | See the wiring below |
| Power | 13.8 V → 5 V 5 A step-down | Preferably fused, with ferrite |
| Storage | SD card | Not read-only (section 7) |
| Enclosure | Metal, grounded | RF in the shack |

The same on every Pi: the pins of the audio port of a Pi 3 or 4, which the Pi 5's PIO reads too.

| Signal | Radio, ACC (13-pin DIN) | Pi header |
|---|---|---|
| DATA2 | 4 | pin 38 (GPIO 20, PCM DIN), through 470 Ω |
| CS | 6 | not connected |
| CLOCK | 5 | pin 12 (GPIO 18, PCM CLK), through 470 Ω |
| GND | 2 | pin 14, beside the clock: all three on the outer row |
| Heartbeat | 12 to 11 | not to the Pi: a plain wire link |

Connect nothing else. The Pi's GPIO takes 3.3 V at most. The Yaesu_ACC_Spectrum project connects
these lines to a 3.3 V ESP32 in the same way, and an FTDX10 works with a Pi 5, Pi 4 and Pi 3 B+ like
this; measure them before connecting a Pi all the same.

On a Pi 3, 4 or Zero 2 W the audio port drives pin 35The audio port drives pin 35 (GPIO 19, PCM FS) and pin 40 (GPIO 21, PCM DOUT): connect nothing there.

### FT-710

USB cable only: the scope comes from the radio's FT4222.

### Possible extension: safety via ACC

Not built. A small board on the GPIO header could hold:

- voltage divider (13.8 V → 3.3 V) to sense whether the radio has power
- hardware watchdog on PTT: if the Pi stalls, the transmitter is released after x seconds (the
  software part, restarting the Pi, is done: section 7)
- optionally the heartbeat answered by the Pi's UART (GPIO14/15) instead of the wire link, so the
  Pi can switch the scope stream off

## 5. Reading the scope with the Pi 5's PIO, or the audio port of a Pi 3 or 4

On the FTDX10 and FTDX101 the radio is the SPI master on the ACC socket: it drives the ~2 MHz
clock and sends a 4096-byte frame 25 times a second. The reader must be an SPI **slave**. Linux
cannot do that in software. Every Pi takes the clock on GPIO 18 and the data on GPIO 20, without CS,
and gives a stream of bits; `scope/acc_pcm.py` finds the frames in it.

- There is no CS, so the frames are found in the bits: every frame ends with 994 zero bytes and
  carries a mark at byte 1699 that differs between the FTDX10 and FTDX101. Once found, the next frame
  starts exactly 4096 bytes later; a frame is only passed on when the next one is in its place. A
  missed clock costs a few frames, never a wrong one.
- `scope.method` (`auto`, `pio`, `pcm`) chooses how the bits are read; `auto` follows
  `/proc/device-tree/model`.

### On a Pi 5: the PIO

The Pi 5's RP1 chip has a PIO block like the Raspberry Pi Pico: small programs that sample the lines in
hardware.

```
ACC ──470 Ω──► GPIO 18 (clock), 20 (data) ──► PIO program ──DMA──► piscu-acc-pio ──pipe──► piscu-lan
```

- `native/piscu-acc-pio.c` holds the PIO program and uses Raspberry Pi's piolib: four instructions
  that take a bit on every falling edge of the clock. DMA brings them to the helper, which writes all
  of them to stdout, first bit on top. `AccPioScope` runs it, restarts it when it stops, and finds the
  frames with the same `FrameFinder` as on a Pi 3 or 4, without its byte swap.
- **Radio off**: piolib ends the program when a read gets no data for a second. So the helper first
  waits until words arrive, and only then starts reading.

Until December 2026 the Pi 5 used a wiring of its own, with CS on GPIO 24, and a PIO program that
started each frame on CS. It worked, but needed another cable than the other Pis. The bit stream works
as well on a Pi 5 with an FTDX10, so the CS wiring was dropped. A first version of the bit stream
waited for a pause of 0.65 ms with the clock high before each frame; the radio has no such pause.

| Checked | How |
|---|---|
| The PIO program | `tests/test_acc_pio.py` runs its very words in a simulator with real FTDX10 frames, with and without pauses, the clock high or low between frames, and with a clock pulse missed; `FrameFinder` finds the frames in what it gives |
| The helper | the same file compiles it against a stand-in for piolib: it writes every word, first bit on top |
| On a real Pi 5 with an FTDX10 | December 2026: the scope as on the CS wiring before, 25 frames per second |

The Pi 5 also has a real SPI slave (RP1 SPI4), but its driver is only in Raspberry Pi's kernel
branches 6.19 and later (checked December 2026). The PIO works, so it is not needed.

### On a Pi 3, 4 or Zero 2 W: the audio port

These have no PIO, but their audio port (PCM/I²S) can take its bit clock from outside:

```
ACC ──470 Ω──► GPIO 18 (clock), 20 (data) ──► audio port ──ALSA──► arecord ──pipe──► piscu-lan
```

- `deploy/piscu-scope-overlay.dts` makes the port a sound card, `piscuscope`, with the radio's clock as
  bit clock (data on the falling edge) and frames of 32 clocks counted by the Pi itself. The installer
  compiles it into `overlays/` and loads it from `config.txt`, in `[pi3]`, `[pi4]` and `[pi02]`
  sections, so one SD card image serves every model.

| Checked | How |
|---|---|
| Finding the frames | `tests/test_acc_pcm.py`: real FTDX10 and FTDX101 frames, as the audio port gives them, starting anywhere, in any pieces, with a clock missed or counted twice; the same frames as the test tool |
| On a real Pi 3 B+ and Pi 4 with an FTDX10 | December 2026, with `tools/pi34-scope-test`: 499 good frames in 20 seconds, none lost, on the falling edge |
| PiSCU-LAN as a whole | December 2026, on a Pi 3 B+ with an FTDX10: CAT and the scope |

## 6. Software architecture (on the Pi)

Language: Python 3.11+ with `asyncio`. The data streams are small (audio ~64 kB/s, scope
~100 kB/s), which Python handles easily. Only the scope helper is in C.

```mermaid
flowchart LR
  subgraph Radio
    CP[CP2105 CAT]
    AC[USB audio codec]
    ACC[ACC SPI scope]
  end
  subgraph Pi["Raspberry Pi: piscu-lan daemon"]
    CATB[cat_bridge<br/>serial port, queue, polling]
    AUD[audio_bridge<br/>ALSA 16 kHz, jitter buffer]
    SCO[scope_source<br/>PIO or FT4222 → frames]
    PROT[sculan_server<br/>UDP 50000-50003, sessions]
    BT[bluetooth<br/>CAT as a serial port]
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
  BT <--> SAFE
  PROT <-->|UDP| PC[Yaesu remote software / FT-Control]
```

Modules:

| Module | Job |
|---|---|
| `protocol/` | Framing, XOR header and body, encode/decode. Pure, no I/O, fully unit-tested against recorded packets |
| `server/` | Four UDP sockets, handshake, sessions (one client at a time), keepalive timeouts. `ptt.py` is the PTT safety |
| `cat/` | Serial port to the radio. One queue, so the client and polling don't interfere. Simulated radio |
| `audio/` | RX and TX audio through ALSA, formats, jitter buffer |
| `scope/` | Frames from the ACC socket through the PIO (FTDX10/FTDX101) or from the FT4222 (FT-710), forwarded unchanged (4096 bytes, ~25/s) |
| `bluetooth.py` | CAT over Bluetooth (section 12) |
| `network.py` | Cable and Wi-Fi settings through NetworkManager |
| `detect.py`, `probe.py` | Find the radio's USB devices, its model and CAT rate |
| `web/` | Installation wizard, status, scope, settings, network, Bluetooth, users, log, update |
| `tools/` | Packet decoder for Wireshark captures |

Configuration in one file (`/etc/piscu-lan/piscu-lan.toml`): radio type, serial port, audio device, UDP base
port, accounts. Passwords are stored as a SHA-256 hash, although they cross the wire almost in the clear.

## 7. How it is built, and what is confirmed

| Part | Confirmed on a Pi 5 with an FTDX10 | Still to be confirmed |
|---|---|---|
| Login, CAT, meters | Yaesu's software; CAT also with ShackAssistant | FT-Control |
| RX audio | Yaesu's software, ShackAssistant | |
| Scope from the ACC socket | 25 frames per second, none lost | FTDX101D/MP |
| Scope from the FT4222 | | FT-710 |
| Rig control in the browser | Yes, with PTT and the SWR guard; also on a Pi Zero 2 W, 3 and 4 | The browser's microphone on the air; FTDX101D/MP and FT-710 (from their CAT manuals, simulated radio only) |
| TX audio and PTT safety | Transmitting and TX audio over the network | The PTT safety limits; tested with the simulated radio only |
| Radio on and off through CAT | On (`PS1;`) | Off (`PS0;`) |
| CAT over Bluetooth | Pairing and CAT | Transmitting, a lost link |
| SD card image, wizard, update, Wi-Fi hotspot | Yes | |

### Server

Choices made where the spec is silent:

- Setup acks echo the channel id of the request.
- Meters are polled (`cat.poll_commands`, default `RM0;`) and forwarded like the real unit's
  unsolicited `RM0` frames (which it sends only when the value changes).
- When a session ends (timeout, new login, shutdown) the radio gets `TX0;` as a safety measure.
- After a failed login, further logins from that IP are ignored for 1 s.
- A web login lasts 30 days and survives a restart: `/etc/piscu-lan/logins.json` (mode 600) keeps a
  SHA-256 hash of each cookie with its end time and user, never the cookie itself. With the browser
  showing a certificate warning it never offers to save the password, so logging in should be rare.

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
- The last capability byte was `0B` on this unit; PiSCU-LAN sends the same. Not captured yet: transmitting.
- The software sends every SETUP twice. The unit answers once per channel, from the CTRL port, with
  that channel's id and packet number 1; the port init ack on the channel's own port follows with 2.
  Session ids start at 1 after power-up. Answering both setups with CTRL's numbers (PiSCU-LAN up
  to 0.2.0) made the software send CTRL keepalives every 3 s instead of every second and give up
  after ~28 s with a timeout on the control port, while CAT and audio kept running.

### RX audio and scope

- **Audio** comes from ALSA via `arecord` on the `plughw` device, which converts the codec's rate to
  16 kHz stereo S16LE, so no resampling in Python. The device clock paces the 10 ms packets. For
  testing there are a test-tone source and a WAV-file source. `arecord` is restarted if it exits
  (radio off, codec gone).
- **Scope** comes from one of two sources. `acc` (FTDX10/FTDX101) reads the ACC socket with the
  Pi 5's PIO or the audio port of a Pi 3, 4 or Zero 2 W (section 5); `piscu-acc-dump` checks the wiring. `ft4222` (FT-710) reads the FT4222 with
  FTDI's LibFT4222 through `ctypes`; **untested on hardware**, checked with `piscu-scope-dump`.
  Both are rate-limited to 25 frames/s.
- **Scope conversion**: frames are forwarded unchanged. The ACC frame layout (section 2) matches
  what the protocol spec saw on the network, and a real SCU-LAN10 has the same fields at the same
  places (section 8). `scope.transform = "invert"` exists for a radio that differs.
- Audio and scope sources run all the time; packets are only sent once the client has initialised
  that port. Audio `frame_seq` starts at 0 per session.

### TX audio and PTT safety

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

### Installation, web interface and network

- **Installer** (`deploy/install.sh`): one command from GitHub, or already done in the SD card image. It installs the packages, the
  program, the PIO helper (compiled on the Pi), a systemd service under its own user, and udev rules
  that keep ModemManager off the radio's serial ports.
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
  visible to other programs on the Pi. No 802.1X, no IPv6 settings.
- **Wi-Fi hotspot** (`hotspot.py`): without a network for 60 s (180 s with saved Wi-Fi networks) the Pi makes an
  access point with NetworkManager's `shared` mode, in memory only. The image is the same for everybody, so the
  standard password is public; a file on the boot partition can replace it, and if that file is wrong there is no
  hotspot at all. A dispatcher script (`deploy/piscu-lan-hotspot.sh`) lets only DHCP, DNS and the web interface
  through. A new Pi makes no hotspot after the 30 minutes for the setup. There is one radio: networks are searched
  before the hotspot starts, joining one ends it, and a failure brings it back with the reason. Wi-Fi is blocked
  until the country is set, so a systemd unit unblocks it on request; the hotspot uses channel 6 in the 2.4 GHz
  band. With HTTPS on, that port is let through as well. Tried on a real Pi (December 2026).
- **Users**: limits of 4 to 32 and 10 to 32 characters as in Yaesu's setting tool, which allows two
  accounts; here ten. The last one cannot be removed, where the SCU-LAN10 returns to its factory login.
- **Defaults from Yaesu's installation manual** (2310-C): UDP 50000, PCM 16 kHz, buffers 200/100 ms
  and the radio menu list in the wizard. For the CAT rate the manual contradicts itself: the text
  says 38400, the menu line 115200bps. 38400 is the maximum on USB for all four radios,
  so that is the default and the highest choice.
- **Scope in the browser**: spectrum and waterfall of the main receiver, about 10 frames per second,
  also without a client connected. The VFO frequency, a frequency axis, the span and the
  scope mode come from the frame itself (section 8, question 2). On the FTDX101 it shows MAIN, SUB or
  both: the web socket sends one message per receiver.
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

### Icon and app

`app.webmanifest` and the icons (drawn by `tools/icon/make.py`) make the page an installable web app, without a service worker. Edge accepts it on localhost,
but not with a self-signed certificate after clicking past the warning (measured January 2027). Do not advise to trust the Pi's certificate on a computer:
it is a CA certificate, so whoever has the Pi's key could then pose as any website there.

For that there is a second certificate (`tls.make_trusted`, Configuration > Certificate), only if the user asks for it. An authority with critical name constraints (the
Pi's name, `.local` and its private addresses) signs one certificate for the Pi; its key is encrypted with a password that is never written and removed
right after. So a stolen SD card gives the Pi's own key, not a way to make other certificates. Hence a renewal is a new authority, to be installed again. It lasts
820 days, because Apple takes at most 825. `trusted-new.pem` is made first and becomes `trusted.pem` when the user has installed it. The ordinary `web.crt` stays and
is used if the other cannot be loaded. A device without the authority warns as before. Measured on Windows (January 2027) with a certificate of the same
design in the user's own root store: Edge and Chrome open the page without a warning and offer the app, also with ESET in between, which replaces
certificates and only passes on trust that Windows has. Trust in the browser's own list is not enough there. Mac, iOS and Android are not tried.

### Plugins

`plugins/` holds extras that come with the program; `KINDS` lists them and nothing is loaded from a file, because this program can key the
transmitter and read the saved logins. `manager.py` keeps one task per plugin that is on, starts it again after a failure, and is the only way to
a plugin. Settings are in `plugins.json` in the state folder, so an update keeps them and a change does not restart the radio server.

Rig control, FT8 / FT4 and the logbook are on the same page, but are no `Plugin`: `web/features.py` keeps which are on in `features.json`. FT8 / FT4
brings the other two with it. Without that file they are on when PiSCU-LAN was set up already, off on a new Pi. Without rig control the web sockets for the radio, the sound and the scope are
refused, so the web never takes the radio. Off, FT8 / FT4 does not decode, and the logbook
answers no requests and neither syncs nor uploads; its file stays open, because the rotator takes the own locator from it.

- A plugin gets its own settings and no access to the radio. It tells what the switch knows, says with `look(hz)` what the switch should be told, and carries out commands.
- Everything that can switch something goes through `Plugins._guarded`: following, the keys on the page, SWAP, AUTOMATIC, each setting written into the switch, and the BCD number. It waits
  for `RigLink.on_air()`: the radio's own answer to `TX;` and `AC;`, at most 1 s old. No answer means no switching. With another client in control PiSCU-LAN asks nothing and only
  hears the answers to that client, so it may have to refuse.
- The manager looks at `RigLink.frequency()` twice a second. That asks `FA; FB; VS; ST;` while the radio is free, without an open page, and else hears the answers to
  the other client. The same outcome must come twice, so turning the dial over a few bands does not make the relays clatter.
- The Meister chooses itself, as with Station Manager: `source=AUTO`, and `freq=` when the band changes. Its own failsafe works only so. AUTOMATIC or MANUAL is in the Meister. From MANUAL to
  AUTOMATIC `freq=` goes first: the other way round it goes to the antenna for the frequency it had before.
- For the Genius PiSCU-LAN chooses, as Station Manager does: the first antenna with the band in `rx`, sent with the port in MANUAL, and the failsafe. When another program
  changes the antenna, it stays until the frequency changes.
- An antenna of the other port is never asked for: the Meister then blocks PTT.
- While a switch is busy, PTT from the web and FT8 are refused. This does not cover the network client, Bluetooth or keying at the radio.
- Settings in the switch: `write` reads them, answers with what would change, and writes only when the same list comes back as `confirm`. Only what differs is sent, a command at a time.
- `ag.py` is the protocol of the Antenna Genius, which the Antenna Meister speaks too: one connection, one command at a time, a
  ping every 5 s. Searching only listens on UDP 9007, and takes the address that a message came from, not the one in it.
- A switch's password is never in an answer to the browser or in a log, and is dropped when the address changes. `network get` is never sent: the Meister answers it with its password.
- `bcd.py` is Station Manager's BCD controller (9600 baud, `SET <n>`). It never offers or opens a serial port of the radio, as opening the second one of a CP2105 can key the transmitter; so
  the port is kept by USB id and serial number, not by a name that can be another device's after a restart.
- Left out from Station Manager: the UDP listener and its continuous update (the frequency comes from the radio), start with Windows, always on top, window size and position, and coming to the front.
- Tested against fake switches (`tests/fake_switch.py`): the Meister after its firmware 2.4, the Genius after the documentation and Station Manager, and a fake serial port.
  With a real Meister following, the antenna keys, SWAP and writing the antennas were tried; its failsafe and a slave, the Genius and the BCD controller not yet.

#### Rotator

`rotator.py` is no `Plugin` and does not go through `Plugins`: that one thinks in ports, bands and a radio to follow. It has its own task, `rotator.json` and routes (`/api/rotator`), and only its row
on the page Plugins is shared. `gs232.py` is the protocol, and knows nothing of the web.

- Writing and reading the serial port have locks of their own, so a stop goes out while an answer is awaited. All writing is done by one thread, in the order given; a stop raises `_orders`, and a
  command with an older number is dropped instead of sent.
- A key has a number of its own for each press. The page repeats it every 0.3 s and the Pi stops after 1 s without. A start that arrives after its own end is ignored.
- What turns already gets `S` before anything else. PathFinder's firmware 1.4 takes `L` while it turns left, or a target the other way, for a stop. It has no time limit on `L` and `R` either.
- `C` and `C2` are understood in the form of an A and of a B, so there is no setting for it. No answer is not 0 degrees, as in PathFinder's Linux server.
- The way to a heading is known from the range and the end stop: interfaces go straight from the number they are at to the number asked for. So the sector to stay out of is checked over the whole way.
  An interface that has an overlap but counts from 0 again in it cannot be checked there.
- `static/rotormap.js` draws the map in the browser, after PathFinder's `WorldMap.cpp`, from PathFinder's `worldmap.bin` (Natural Earth 1:50m, public domain). The Pi only
  sends the file. The land is drawn once per size, place and theme, the night once a minute, and the needle twice a second on top.
- OpenStreetMap is a choice per browser. The browser asks for the 16 tiles of zoom 2 only when that map is shown, and `rmapOsm` puts them round the station. The Content-Security-Policy allows images
  of `tile.openstreetmap.org` for it. Its tile policy wants the credit in sight, the `Referer` sent, and no tiles fetched beforehand.
- `.gitattributes` has `*.bin binary`: as text, Git took 27 bytes out of `worldmap.bin`.
- `pathfinder.py` is PathFinder's TCP protocol, with the same methods as `gs232.Port`, so the rest does not know the difference. Its server pushes the position. It says 0 when the interface does not
  answer, so exactly 0 from more than 20 degrees away counts as no answer. On a GS-232B its `GOTO_EL` sends the old azimuth along, and that of the Windows program the last azimuth it was told: so an
  elevation goes only when the azimuth is there, after a `GOTO` to that one.
- A lost network is no stop: `STOP` cannot arrive, and the server does not stop by itself. The page then says so.
- `static/propagation.js` has the antennas and the colours. Bands, needed signal and colours are those of ShackAssistant. `/api/rotator` tells what the radio is tuned to only when the page asks with `radio`.
- Both maps are "places" in `rotormap.js`: the latitude and longitude of each pixel. Land, night, propagation and sectors are painted from that, whatever the projection.
- Tested against `tests/fake_rotor.py` and `tests/fake_pathfinder.py`, which behave as PathFinder's firmware and Linux server. Not yet with a real interface, server or rotator.

#### VOACAP

The chance to be heard, for the whole world at once, worked out on the Pi without internet. The page of the rotator shows it.

- `native/piscu-voacap.c` is VOACAP's method 30, translated from the C# of ShackAssistant, with its monthly maps in `piscu-voacap.bin`. Where it comes from and the notices: `native/NOTICE-VOACAP.txt`.
  It is built with `-ffp-contract=off`: an ARM otherwise joins a multiplication and an addition, which rounds differently from the program that it is checked against.
- It prints a row of the map when that is ready: the row's number, then a byte for each point, 0 to 255 for a chance of 0 to 1. `part` and `parts` share the rows between processes.
- `web/voacap.py` starts one process for every two cores. Each asks for the lowest priority (`SCHED_IDLE`), so sound, scope and PTT go first. First a map with points 10 degrees apart, then 2. If that
  would take over 45 s, going by the first one, it is 5 degrees.
- `POST /api/voacap` with `page`, `question` and `have` gives what there is, at once; the page asks again until `whole`. Another question from a page ends its one before, and a page that has not asked for 8 s
  is gone. Pages do not end each other's. The last 60 maps are kept.
- The sunspot numbers are NOAA's predictions up to December 2030, in `web/voacap.py`.
- Checked against more than 4000 values printed by VOACAP itself (within 1 of the last digit), and against the C# for 14,400 random paths. The tests need a C compiler.

### Not built

- Read-only SD card. The overlay file system of `raspi-config` would also throw away the settings
  that the web interface saves, and updates. It needs a small writable partition and changes the way
  the Pi starts, so it has to be developed on a real Pi.
- Pausing the scope during TX (the FT-710 write-up says frames are garbled while
  transmitting; what the ACC stream does during TX is not known yet).

## 8. Open questions and risks

1. **Scope source per radio.** FTDX10: ACC socket through the Pi 5's PIO, works. FTDX101: the same, not
   tried yet. FT-710: internal FT4222 over USB, not tried yet (also on the ACC socket? unknown).
2. **Forwarding the scope frame unchanged: confirmed for the FTDX10.** ShackAssistant measured the
   network frames of a real SCU-LAN10: span and mode at byte 0x0BD6, picture centre at 0x0BDA, VFO
   at 0x0BDE, drawn centre at 0x0BE2 and left edge at 0x0BE6 (big-endian Hz). The ACC capture in
   `tests/data` has the same fields at the same places (864.5 kHz, 863 kHz, 863 kHz, 860 kHz). On
   the FTDX101 and FT-710 these fields sit elsewhere (below). During TX the drawn centre moves to the carrier.
   Decoded by ShackAssistant (`ScuRemote.RangeOf`) and checked against that capture:
   - Byte 0x0BD6: low nibble the span index as in `SS05` (0–9: 1, 2, 5, 10, 20, 50, 100, 200,
     500 kHz, 1 MHz), high nibble the mode (0 CENTER, 4 CURSOR, 8 FIX).
   - CENTER: the picture runs from drawn centre (0x0BE2) − span/2 to + span/2. 0x0BDA is the
     filter centre (VFO − 1500 Hz in LSB); the web scope shades the width set on the panel around it.
   - CURSOR and FIX: from the left edge (0x0BE6) to left edge + span, with no correction.
   - Only bins 29–820 of the 850 (792 points) cover the span; 29 at each side lie outside it.
   - In the capture: 0x0BD6 = `04` is 20 kHz CENTER, so 853–873 kHz, and the carrier at bin 464.5
     comes out at 864.01 kHz (real: 864 kHz). The web scope uses this (`scope_range` in
     `protocol/messages.py`) for a frequency axis.
   - FTDX101, from the one capture in `tests/data` (both receivers 200 kHz CENTER). MAIN: span 3062 (low
     nibble, 7 = 200 kHz), filter centre 3064, VFO 3068, drawn centre 3072, left edge 3076. SUB: span 3084,
     filter 3086, MAIN's VFO again at 3090, drawn centre 3094, left edge 3098; its own VFO as five BCD bytes
     at 3008. Check: MAIN and SUB show the same signals 81 points apart, which is their 20.56 kHz at 792
     points for 200 kHz. The mode nibble is 4 in CENTER, as P3 of `SS06`, so not the FTDX10's code; CURSOR
     and FIX were not seen. The AF-FFT has the FTDX10's scale: the RTTY filter at 105 Hz below the VFO
     passes around 2230 Hz (2125 + 105).
   - FT-710, from wfview (not checked here): span 2932 (low nibble), mode 2952 (0 CENTER, 1 CURSOR, 2 FIX),
     left edge 3044, and three frequencies before it (3032, 3036, 3040), taken as filter, VFO and drawn
     centre because the FTDX10 and FTDX101 have them in that order.
   - On these two the radio's answers to `SS05` and `SS06` win over the frame while the panel has control.
3. **Unexplained bytes in the handshake** (`01 25 01 3F 51` in the auth reply; the FTDX10 gave
   `…EA`, and `…0B` was seen too; `51 C3 96` in the follow-up step). PiSCU-LAN always sends the first
   value, and Yaesu's software accepts that.
4. **TX audio**: layout known (section 7), but no capture of it has been compared yet. A real
   SCU-LAN10 with FTDX10 is available, so a capture with PTT active is possible. `piscu-decode`
   shows the header. Also check that the client keys with `TX1;`/`MX1;`: the PTT safety only knows
   those.
5. **Power on/off: decided, through CAT.** `PS1;` over USB switches on an FTDX10, so ACC pin 1
   stays unconnected. Switching off with `PS0;` is not confirmed on a radio yet.
6. **Latency**: the Yaesu software uses 200 ms send and 100 ms receive buffers. Jitter on the Pi
   side must stay within that. The service therefore has a higher priority (`Nice=-10`), Wi-Fi power
   saving is off, and pauses in the sound are logged.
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
| Bluetooth (optional) | CAT over Bluetooth | BlueZ |
| Read-only root (not built) | survive power cuts in the shack | overlayfs |
| SSH (optional) | maintenance | `openssh-server` |

Not needed: desktop, HDMI/GPU, printing, a real-time kernel (the client already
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

### Choice

**Raspberry Pi OS Lite, 64-bit.** The installer puts PiSCU-LAN on it, and the SD card image is the same
system with the installer already run. `piscu-lan` is a systemd service under its own user.

An image of its own with Buildroot would be smaller and read-only by design, but every dependency then
has to be packaged. There are no plans for it.

## 10. Needed for development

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

## 12. CAT over Bluetooth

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
