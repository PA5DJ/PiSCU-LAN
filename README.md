# PiSCU-LAN

An open replacement for the Yaesu **SCU-LAN10** network interface, built on a Raspberry Pi 3, 4, 5 or Zero 2 W.

The Pi connects to the radio (FTDX10, FTDX101D/MP or FT-710) by USB and speaks
the same UDP protocol on the network as the real SCU-LAN10. The existing Yaesu remote software
therefore works unchanged, with CAT, RX/TX audio and the spectrum scope. The radio can also be operated
from a web browser, without any other software: with scope and sound, FT8 and FT4, and a logbook. An Antenna Genius or
Antenna Meister can follow the radio.

> [!IMPORTANT]
> **PiSCU-LAN needs a Raspberry Pi 3, 4, 5 or Zero 2 W** with the 64-bit Raspberry Pi OS. All four
> have been tried, and the wiring is the same on each: [which Pi](#which-raspberry-pi).

**[Guide with pictures](docs/GUIDE.md):** wiring, installation, the wizard and every page.

**[No browser warning, and PiSCU-LAN as an app](docs/CERTIFICATE.md):** the steps with pictures.

![Rig control in the web interface: scope, waterfall and the radio's controls](docs/images/radio.png)

## Status

All planned parts are built. This is what has been tested up to 1 January 2027:

- ✅ works on a real radio
- 🧪 tested with the simulated radio only
- ❌ not tested yet

| | FTDX10 | FTDX101D/MP | FT-710 |
|---|---|---|---|
| **Remote software** | | | |
| Yaesu's LAN software: login, CAT, meters, RX audio | ✅ | ❌ | ❌ |
| ShackAssistant: CAT and RX audio | ✅ | ❌ | ❌ |
| Transmitting over the network: TX audio and PTT | ✅ | ❌ | ❌ |
| **Spectrum scope** | | | |
| Reading it from the radio | ✅ ACC cable, 25 frames per second | ❌ ACC cable | ❌ USB, needs FTDI's libft4222 on the Pi |
| Its frequency scale in the browser | ✅ | 🧪 checked with one real capture | 🧪 taken from other software |
| **Rig control in the browser** | | | |
| Tuning, bands, modes, filters, meters | ✅ | 🧪 | 🧪 |
| The radio's sound | ✅ | ❌ | ❌ |
| Internal tuner and TUNE | ✅ | 🧪 | 🧪 |
| Scopes of MAIN and SUB together | – | 🧪 | – |
| PTT from the browser | ✅ | 🧪 | 🧪 |
| The browser's microphone on the air | ✅ | 🧪 | 🧪 |
| **FT8 and FT4 in the browser** (a trial, Pi 4 or later) | | | |
| FT8: receiving, and making QSOs | ✅ | 🧪 | 🧪 |
| FT4 | 🧪 | 🧪 | 🧪 |
| **Switching and safety** | | | |
| Switching the radio on | ✅ | 🧪 | 🧪 |
| Switching the radio off (`PS0;`) | ✅ | 🧪 | 🧪 |
| High SWR: warning, and PTT off after 10 seconds | ✅ | 🧪 | 🧪 |
| PTT safety: longest transmission, unkeying when the link is lost | ✅ | 🧪 | 🧪 |
| **CAT over Bluetooth** | | | |
| Pairing and CAT | ✅ | ❌ | ❌ |
| Transmitting, and how soon a lost link stops it | ✅ | ❌ | ❌ |

The panels for the FTDX101 and FT-710 were built from Yaesu's CAT manuals. If you have one of these radios,
please [report](https://github.com/PA5DJ/PiSCU-LAN/issues) what works and what does not.

These parts do not depend on the radio:

| | |
|---|---|
| SD card image, wizard, updates | ✅ |
| HTTPS with the Pi's own certificate | ✅ |
| Wi-Fi hotspot when there is no network | ✅ |
| Logbook on the Pi, with ADIF import and export | ✅ |
| Working in a network logbook of ShackAssistant | ✅ |
| Making a new network logbook on the server | ❌ tried with a stand-in server only |
| Uploading QSOs to QRZ.com, Club Log, eQSL.cc and HRDLog.net | ✅ |
| Reporting to PSK Reporter | ❌ |
| Antenna Meister: following the radio in AUTOMATIC, choosing an antenna, SWAP, and writing bands per antenna | ✅ |
| Antenna Meister: failsafe and a slave | ❌ tried with a stand-in switch only |
| Antenna Genius | ❌ tried with a stand-in switch only |
| BCD controller for the band | ❌ tried with a stand-in only |

Which Raspberry Pi was tested with what is under [Which Raspberry Pi?](#which-raspberry-pi)

The answers to Yaesu's software were compared with a capture of a real SCU-LAN10. See
[docs/DESIGN.md](docs/DESIGN.md) for how the SCU-LAN10 works, the hardware, the software
architecture and the open questions.

## In short

- **Hardware:** Raspberry Pi 3, 4, 5 or Zero 2 W, USB cable to the radio, 13.8 → 5 V power supply. For
  the scope of an FTDX10/FTDX101 also a cable from the radio's 13-pin ACC socket to the Pi's GPIO pins.
- **Scope:** on the FTDX10/FTDX101 it leaves the radio as SPI on the ACC socket, with the radio as
  master. The Pi 5 reads it with its PIO hardware, the Pi 3, 4 and Zero 2 W with their audio port, so
  no extra electronics are needed. The FT-710 sends it over USB.
- **Rig control:** operate the radio from a browser on a computer, tablet or phone, with scope and sound.
- **FT8 and FT4:** the Pi decodes and makes the signals itself, with the programs of WSJT-X; the browser only shows
  the page. A trial, for a Pi 4 or later.
- **Logbook:** for QSOs in every mode, on the Pi or shared with ShackAssistant through a database server.
- **Plugins:** control of a 4O3A Antenna Genius or a PA5DJ Antenna Meister, which then follows the radio's band.
- **Software:** Python/asyncio daemon with four UDP channels (CTRL, CAT, AUDIO, SCOPE) and a web
  interface.

## Which Raspberry Pi?

CAT and sound go over USB and work on any of them. The difference is the spectrum scope of the FTDX10
and FTDX101:

- The radio sends the scope over its ACC socket at about 2 million bits per second, and sets the pace
  itself. The Pi has to keep up with every clock pulse; one missed pulse spoils the picture.
- Linux cannot do that with ordinary GPIO pins, however fast the processor is. Each Pi needs hardware
  that does it. The pins are the same on every Pi: those of the audio port of a Pi 3 or 4, which the
  PIO of a Pi 5 can read too. One cable fits every Pi.

| Pi | Reads the scope with | Tested with an FTDX10 |
|---|---|---|
| **Pi 5**, Pi 500, CM5 | **PIO** in its RP1 chip: small programs that read the pins apart from Linux | ✅ Pi 5: everything marked ✅ [above](#status) |
| **Pi 4**, Pi 400, CM4 | its **audio port** (PCM), which can follow the radio's clock | ✅ Pi 4: rig control; the scope also with a [separate test](tools/pi34-scope-test/README.md) |
| **Pi 3**, CM3 | the same | ✅ Pi 3: rig control; the scope also with the separate test (Pi 3 B+) |
| **Zero 2 W** | the same | ✅ rig control |

On every Pi the scope goes to pins 12 (clock), 38 (data) and 14 (GND); CS is not connected.
PiSCU-LAN finds out which Pi it runs on and reads the scope in its way. The installer sets
up the audio port of a Pi 3, 4 or Zero 2 W (`deploy/piscu-scope-overlay.dts`); there is then no audio
HAT possible, and Pi pins 35 and 40 must stay free. The Pi 1, 2 and the first Zero cannot run the
64-bit system and are not supported.

The Pi 500, Pi 400 and the Compute Modules have the same chips, but have not been tested. The Pi 3 and Zero 2 W are
slower and have less memory than a Pi 5. [FT8 and FT4](#ft8-and-ft4) need a Pi 4 or later.

## Install

You need a [Raspberry Pi 3, 4, 5 or Zero 2 W](#which-raspberry-pi). There are two ways; both end in the same wizard in your browser.

### With the SD card image

1. Download `piscu-lan-….img.xz` from the [releases](https://github.com/PA5DJ/PiSCU-LAN/releases), if
   there is one yet.
2. Write it to an SD card (8 GB or larger) with [Raspberry Pi Imager](https://www.raspberrypi.com/software/):
   choose **Use custom** as the operating system. One image serves every Pi.
3. Put the card in the Pi, connect it to your router **with a cable**, connect the radio and switch
   both on. Wait two minutes. No cable, or a Zero 2 W? See [Without a network cable](#without-a-network-cable).
4. Open <http://piscu-lan.local> in a browser, or the Pi's address from your router's device list.
   The Pi sends the browser on to HTTPS with a certificate of its own, so the browser warns once
   ("not private" or "not secure"): choose to continue. The status page shows the certificate's
   SHA-256 fingerprint if you want to check it is this Pi's.

The image has no setup code, so do this within 30 minutes after switching the Pi on. After that the
wizard stays closed until the Pi starts again. Wi-Fi can be set in the wizard.

Imager offers no OS customisation (user, SSH, Wi-Fi) for a custom image, and PiSCU-LAN does not need
it. For a terminal on the Pi, switch on SSH in the web interface under **Network**, then log in with
`ssh pi@piscu-lan.local`, password `pisculan`, which you must change at the first login. A screen on the
Pi may ask for a new user; you can ignore it.

#### Without a network cable

A few minutes after it starts without a network, the Pi makes a Wi-Fi network of its own.

1. Join `PiSCU-LAN-xxxx` with a phone or computer, password `pisculan`. If the phone says that this network
   has no internet, stay connected.
2. Open <http://10.42.0.1>, continue past the browser's warning and go through the wizard. In step 4, set the country and add your own Wi-Fi network.
3. The hotspot goes away. Join your own Wi-Fi again and open <http://piscu-lan.local>. If the Pi could not join,
   for example because of a wrong password, the hotspot comes back and the page says why.

The password is the same for everybody, so somebody nearby could get to the wizard before you. To prevent that,
make a text file `piscu-lan-hotspot.txt` on the SD card's `bootfs` partition with a password of your own (8 to 63
characters) before the first start.

### On an existing Raspberry Pi OS

This needs the 64-bit version; Lite is enough. Log in on the Pi and run:

```sh
curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo bash
```

At the end it shows a web address and a setup code. Open the address in a browser.

### The web interface

The wizard finds the radio, shows how to wire the scope, sets your login and, if you want, the network.
After that the same address has:

- **Rig control:** the radio in the browser, on a computer, tablet or phone. Scope and waterfall (click to
  tune), bands, modes, VFO, filters with the audio passband, meters, the radio's sound, and PTT with the
  browser's microphone. **Start control** takes the radio; other connections wait until you stop.
  The panel fits itself to the FTDX10,
  FTDX101 or FT-710; on an FTDX101 it can show the scopes of MAIN and SUB together.
  **⛶ Full screen** fills the screen with it. Switching the internal tuner on and TUNE ask first, for an
  external tuner or amplifier. An SWR of 3 or more while transmitting gives a warning, and after 10 seconds
  the Pi ends a transmission keyed in the browser.
- **FT8 / FT4:** [see below](#ft8-and-ft4).
- **Logbook:** [see below](#logbook).
- **Antenna Genius** and **Antenna Meister:** only when you switched them on, [see below](#plugins).
- Under the gear **⚙**: **Status** (the connections, the sound and scope streams), **Logs** (kept over a restart),
  **Logbook settings**, and **Configuration** (radio and ports, network, Bluetooth, plugins, users and updates).

While someone operates the radio in the browser and the remote software wants to connect, the page asks whether to accept.
After that PiSCU-LAN only works as an SCU-LAN10 until you start control again.

The web interface uses HTTPS with a certificate the Pi makes itself, so the browser warns once. A browser
stays logged in for 30 days. Without that warning, and as an app: see
[the guide](docs/GUIDE.md#without-the-browsers-warning-and-as-an-app).

- **Network:** the router gives the Pi its address (DHCP) unless you choose a fixed one, for the cable
  and for each Wi-Fi network. Several Wi-Fi networks can be saved, in order of preference. A changed
  address must be confirmed within 3 minutes, otherwise the old settings come back, so a mistake does
  not lock you out. A cable is better for the radio's sound than Wi-Fi.
- **Wi-Fi hotspot:** comes back whenever the Pi has no network for some minutes, for example after a change
  of router. It gives access to this web interface only, not to the radio. It can be switched off under **Network**.
- **Users:** up to 10, each with a username of 4 to 32 and a password of 10 to 32 characters. One can be
  connected at a time, and each can change all settings.
- **Time:** the Pi sets its clock over the internet. Without internet, choose a time server of your own, or take the time of
  your computer or phone, under **Configuration**. FT8 needs the time right within a second.
- **Radio menu:** the wizard lists the settings from Yaesu's SCU-LAN10 manual, such as CAT-1 RATE
  38400bps.
- **Hardware:** the wizard says which Pi it is, and draws the 40-pin header with the pins for the scope.
- **SSH:** off until you switch it on under **Network**. See above for the first login.
- **Start over:** **Settings** can put back the standard settings and open the wizard again.

Updating from the web interface runs the installer again. Do this once after installing from an SD card
image, as the image can be older than the newest version.

#### FT8 and FT4

![FT8 in the browser: the waterfall, the decoded messages and a QSO going on](docs/images/digi.png)

A trial, for a Pi 4 or later. The Pi decodes the radio's sound itself, so no computer with WSJT-X is needed, and no sound
has to leave the Pi. It works much like WSJT-X:

- Waterfall, band activity with DXCC names, and WSJT-X's colours for what is new in your logbook.
- Double-click a station to answer it, or call CQ; the messages follow each other by themselves, and can be changed by hand.
- The finished QSO goes to the logbook.
- If you switch it on, what you hear is reported to [PSK Reporter](https://pskreporter.info).

It transmits only while you have control and the page is open, in DATA-U or USB, with the same safety as PTT from the browser. It also
stops after 3 minutes without a step in the QSO or something you do; you can set 1 to 30 minutes.

The installer downloads the decoder (`jt9`, `ft8code` and `ft4code` of [WSJT-X](https://wsjt.sourceforge.io/wsjtx.html), GPL-3.0) and
the list of countries from Debian, on a Pi 4 or later only.

#### Logbook

![The logbook page](docs/images/logbook.png)

For QSOs in every mode: log them under **Rig control**, where the page shows at once whether you worked the station before, or
let FT8 do it.

- **On the Pi:** one or more logbooks, each with a callsign and locator. Import and export as ADIF, for most programs or
  made for ShackAssistant.
- **Network Logbook:** work in the logbooks that ShackAssistant keeps on a MySQL or MariaDB server, from the Pi and
  your computers together. The Pi keeps a copy, so you can go on when the server is away; what waits goes there later.
  Contest logbooks can only be used in ShackAssistant.
- **Edit** one QSO with all its fields, or many at once, and keep track of QSL cards. The right mouse button opens a menu with all of it.
- **Look up** a callsign at QRZ.com, with your own login. All details need QRZ's XML subscription.
- **Uploads** to QRZ.com (paid subscription), Club Log, eQSL.cc and HRDLog.net, right after logging. All are off until
  you fill them in. By itself the Pi only uploads what is logged on the Pi, not what you import or what was logged before. Those
  QSOs you can choose in the list and send by hand.

#### Plugins

![The page of the Antenna Meister: AUTOMATIC, SWAP and the antennas of both ports](docs/images/plugin-meister.png)

Extras that come with PiSCU-LAN, switched on under **Configuration**, **Plugins**. There are two, each for an antenna switch on your
network: the **Antenna Genius** of 4O3A and the **Antenna Meister** of PA5DJ.

- In **AUTOMATIC** the antenna follows the radio's band, also without a web page open. In **MANUAL** you choose it on the page.
- The bands, antennas and failsafe can be set on the page too, and a BCD controller on a USB port of the Pi can switch a filter or amplifier.
- PiSCU-LAN switches nothing while the radio transmits, or does not say whether it does. Let the PTT line go through the antenna switch all the
  same: see the [guide](docs/GUIDE.md#plugins) for what PiSCU-LAN cannot prevent.

### The USB cable

The radio's USB cable provides:

- **Audio interface:** streams both ways all the time a client is connected. CAT decides when the
  radio transmits.
- **Serial port "Enhanced":** CAT, passed on as it is.
- **Serial port "Standard":** PTT and keying lines. PiSCU-LAN never opens it, because that alone can
  key the transmitter.

Do the first transmit tests into a dummy load, and keep the radio's VOX off: with audio always
streaming it could key the transmitter.

### Wiring the 13-pin ACC socket to the Pi (FTDX10/FTDX101)

This cable carries the scope only; CAT and audio go over USB. The FT-710 does not need it: its scope comes over USB,
for which FTDI's libft4222 must be installed on the Pi (PiSCU-LAN does not bring it). You need
a 13-pin DIN plug, two 470 Ω resistors and four wires. **Switch off the radio and the Pi first.**
The wiring is the same on every Pi.

The wizard and **Settings** also draw the Pi's 40-pin header with the pins to use marked, numbered as in
Raspberry Pi's [documentation](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio).

![Wiring between the radio and the Pi, signal connections only: the ACC plug with three wires and two resistors to the 40-pin header, the link between ACC pins 11 and 12, the USB cable, three optional status LEDs on Pi pins 11, 13 and 15, and an optional fan on Pi pins 31 and 33](docs/images/wiring.svg)

On the Pi, the three wires go to the outer row (the even pins):

```
            inner row   outer row (edge of the board)
                 11  |  12   CLOCK
                 13  |  14   GND
                     ...
                 37  |  38   DATA 2
```

All 13 pins of the radio's socket:

| ACC pin | Name | Connect to |
|---|---|---|
| 1 | POWER ON | nothing |
| **2** | GND | **Pi pin 14** |
| 3 | DATA 1 | nothing |
| **4** | DATA 2 | **Pi pin 38** (GPIO 20), through 470 Ω |
| **5** | CLOCK | **Pi pin 12** (GPIO 18), through 470 Ω |
| 6 | CS | nothing |
| 7 | 3.3 V | nothing |
| 8 | 13.8 V | **nothing: this destroys the Pi** |
| 9 | (PTT) | nothing |
| 10 | (SEND) | nothing |
| **11** | CNT RX | **ACC pin 12**, with a plain wire |
| **12** | CNT TX | **ACC pin 11**, the same wire |
| 13 | GND | nothing |

On a Pi 3, 4 or Zero 2 W, connect nothing to Pi pins 35 and 40: the audio port uses them. Remove any
audio HAT.

A Pi 5 used to have a wiring of its own, with CS, on pins 16, 18, 20 and 22. It is gone: rewire such a
cable to the pins above.

#### Status LEDs (optional)

Three LEDs show the state of PiSCU-LAN. They go to the inner row (odd pins) of the header. Each LED
gets a 470 Ω resistor in series, from the Pi pin to the anode; all cathodes go to GND on Pi pin 9. A
pin that is high switches its LED on. The PiSCU-LAN HAT has these LEDs on board.

| Pi pin | GPIO | LED | Shows |
|---|---|---|---|
| 15 | 22 | SCOPE | on: scope frames come in well; blinks: bits come in but the frames go wrong |
| 13 | 27 | LAN/WIFI | on: network cable; blinks: Wi-Fi only, or the hotspot; off: no network |
| 11 | 17 | BT | on: a device is connected over Bluetooth |
| 9 | | GND | the cathodes of all three LEDs |

#### Fan (optional)

A 4-wire 5 V fan follows the CPU temperature: it starts at 55 °C and runs at full speed from 70 °C
(`fan_start` and `fan_full` under `[hat]` in the configuration file). The PiSCU-LAN HAT has this circuit on board.

| Pi pin | GPIO | Fan wire | Through |
|---|---|---|---|
| 33 | 13 | PWM (pin 4, blue) | 100 Ω to the gate of a 2N7002; 100 kΩ from gate to GND; the drain to the PWM wire, the source to GND |
| 31 | 6 | TACH (pin 3, green) | 1 kΩ; the Pi's own pull-up is used |
| 4 | | +5 V (pin 2) | direct |
| 9 | | GND (pin 1) | direct |

The FET inverts the PWM: a high pin slows the fan down, and a Pi that is off or starting lets the fan
run at full speed. Do not connect the PWM wire straight to the Pi: the software expects the FET.

#### For every Pi

- **Pin numbers:** use the numbers moulded in the plug or the drawing in the radio's manual. The
  solder side is the mirror image of the front.
- **The link between 11 and 12** answers the radio's once-a-second "alive" message. Without it the
  radio sends no scope data.
- **Before connecting the Pi,** check with a multimeter that there is no 13.8 V on the three wires
  and no short to pin 8. The Pi's pins take 3.3 V at most. The
  [Yaesu_ACC_Spectrum](https://github.com/mm5agm/Yaesu_ACC_Spectrum) project measured 3.3 V on
  these signals, and this wiring works between an FTDX10 and a Pi 3, 4, 5 and Zero 2 W.
- **To test:** `sudo systemctl stop piscu-lan`, then `sudo /opt/piscu-lan/bin/piscu-acc-dump`. It
  should show about 25 frames per second. Afterwards: `sudo systemctl start piscu-lan`.

### Connecting

In FT-Control (Connection Setup), the Yaesu software or ShackAssistant:

| Field | Value |
|---|---|
| Host | the Pi's IP address |
| Port | 50000; leave CAT, Audio and Scope on `auto` (50001-50003), unless you changed them under **Settings** |
| User, Password | as chosen in the wizard |
| Format | any; PCM (16 kHz) is the best, u-Law (8 kHz) uses the least bandwidth |
| Send / receive buffer | 200 ms / 100 ms |

## Development

The parts:

- **Protocol library** in `src/piscu_lan/protocol`: framing, obfuscation and message bodies, no I/O.
  `piscu-decode` shows packets copied from Wireshark.
- **Server** `piscu-lan`: login, sessions, keepalives and CAT to the radio's serial port. There is also a
  simulated radio and a test client, `piscu-client`.
- **RX audio** through ALSA (`arecord`, 16 kHz stereo, 10 ms packets), **TX audio** through `aplay`.
- **Scope** from the ACC socket through the Pi 5's PIO or the audio port of a Pi 3, 4 or Zero 2 W, or from
  the FT-710's FT4222; 25 frames/s.
- **PTT safety:** a maximum transmit time, unkeying when the link is lost, and a stop that is repeated
  until the radio confirms it. A program or Pi that hangs is restarted and then unkeys the radio. Also set
  the radio's own TX TIME OUT TIMER.
- **SWR guard** for the browser's PTT: a warning from SWR 3, and the transmission ends after 10 seconds.
- **FT8 and FT4** in `web/digi*.py`: recording in slots on the Pi's clock, WSJT-X's `jt9` for decoding, and sending through the
  browser's PTT.
- **Logbook** in `web/logbook.py` (SQLite), with ShackAssistant's database in `web/shackassistant.py` and the uploads in
  `web/upload.py`. Another program's database can be added in `web/servers.py`.
- **Plugins** in `plugins/`: the antenna switches. They come with the program; nothing is loaded from elsewhere.
- **Web interface, installer and SD card image**, tested automatically on 64-bit ARM Linux.

At the first transmission, check that the log says "transmitting". If it does not, the PTT safety does
not recognise how your software keys the radio.

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # Windows: .venv\Scripts\pip
.venv/bin/pytest

# Emulator with simulated radio, audio and scope, and a client talking to it:
.venv/bin/piscu-lan --simulate
.venv/bin/piscu-client 127.0.0.1 "FA;" "MD0;" "ID;"
.venv/bin/piscu-client 127.0.0.1 --listen 10 --record rx.wav --scope

# Web interface on http://localhost:8080 with a simulated radio. The web interface writes its
# settings into the config file, so give it a copy outside the repository:
mkdir -p ~/piscu-dev && printf '[web]\nport = 8080\nbind = "127.0.0.1"\nsetup_code = "123456"\n' > ~/piscu-dev/piscu-lan.toml
.venv/bin/piscu-lan -c ~/piscu-dev/piscu-lan.toml --simulate

# The web interface of a real Pi as localhost, through SSH (switch SSH on in the web interface first):
ssh -N -L 8080:localhost:80 USER@piscu-lan.local     # then open http://localhost:8080 (stays on HTTP)

# Transmit a 16 kHz 16-bit WAV file. With a real radio this puts it on the air!
.venv/bin/piscu-client 127.0.0.1 --transmit tx.wav

# On the Pi: check the scope source
.venv/bin/piscu-acc-dump --frames 100 --out frames.bin     # FTDX10/FTDX101: ACC socket
.venv/bin/piscu-scope-dump --frames 100 --out frames.bin   # FT-710: the radio's FT4222

# With a real radio (CAT serial port), using a config file:
.venv/bin/piscu-lan -c config/piscu-lan.example.toml --radio /dev/ttyUSB0

# The pictures of the guide (needs Playwright and Edge or Chrome):
.venv/bin/python tools/screenshots/shoot.py

.venv/bin/piscu-decode 5a5a0e00000101a0a15e585d595a5b585956
```

Settings are in [config/piscu-lan.example.toml](config/piscu-lan.example.toml).

The protocol implementation follows the reverse-engineered
[sculan10-protocol](https://github.com/greenclock/sculan10-protocol) specification (MIT), completed
with captures of Yaesu's own software and a real SCU-LAN10.

## CAT over Bluetooth

The Pi can also give a program the radio's CAT port as a Bluetooth serial port (SPP), for a computer or
Android device without a network. The web interface only offers it when the Pi has Bluetooth: not on a
Compute Module without wireless, or with `dtoverlay=disable-bt`. Raspberry Pi OS keeps Bluetooth blocked
(rfkill) until the Wi-Fi country is set; PiSCU-LAN unblocks it, as Bluetooth needs no country. It carries CAT only, no sound or scope. One client can be connected at a
time, on the network or on Bluetooth; the other has to wait. iPhones and iPads do not support SPP.

1. In the web interface, open **Bluetooth**, switch it on and choose **Pair a new device**.
2. Add the Pi in the Bluetooth settings of the computer, compare the codes and choose **Pair** on both.
3. In the program, choose the outgoing COM port that Windows made for the Pi. Any baud rate works. Set PTT
   to CAT, as RTS and DTR do nothing.

The PTT safety works here too, but Bluetooth has no keepalives: when the link drops, it can take about
20 seconds before the Pi notices and stops a transmission.

## Security

The SCU-LAN10 protocol has no real encryption. Do not expose it directly to the internet; use a
VPN (for example WireGuard on the Pi). The same goes for the web interface: its HTTPS certificate is made by
the Pi itself, which keeps the link private but does not prove to a browser which Pi it is (the status page
shows the fingerprint to compare). The login is shared by both, so choose a password you use nowhere else. Leave SSH off when you do not need it,
and change its first password `pisculan` at once (the Pi asks for that).

The logins for QRZ.com, the uploads, the database server and an antenna switch are kept on the Pi, in files that only its service can read. The web
interface never shows them again, but whoever has the SD card can read them. For ShackAssistant's logbooks the upload logins
are on the database server. The connections to that server and to
an antenna switch are not encrypted: use them on your own network or through a VPN only.

## Disclaimer

Not affiliated with Yaesu Musen. "Yaesu", "SCU-LAN10", "FTDX10", "FTDX101" and "FT-710" are
trademarks of their respective owners and are used descriptively only. This project contains no
Yaesu firmware or software.

Use PiSCU-LAN at your own risk. The author is not responsible for any damage to your radio, Raspberry
Pi or other equipment, for example from wrong wiring or from transmitting. See also sections 15 and
16 of the [license](LICENSE).

## License

GPL-3.0, see [LICENSE](LICENSE).
