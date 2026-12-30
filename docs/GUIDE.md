# PiSCU-LAN guide

From a bare Raspberry Pi to a working connection, with pictures of every page.

The pictures were made with a simulated radio and example addresses. Yours will show other values.

1. [What you need](#1-what-you-need)
2. [Connect the radio](#2-connect-the-radio)
3. [Install PiSCU-LAN](#3-install-piscu-lan)
4. [The wizard](#4-the-wizard)
5. [Connect your software](#5-connect-your-software)
6. [The web interface](#6-the-web-interface)
7. [If something does not work](#7-if-something-does-not-work)

## 1. What you need

- Raspberry Pi 5, or a Pi 3, 4 or Zero 2 W ([which Pi](../README.md#which-raspberry-pi)), with its own power supply (Pi 5: 5 V, 5 A) and an SD card of 8 GB or larger
- USB A-B cable to the radio
- Network cable to your router
- For the scope of an FTDX10 or FTDX101: a 13-pin DIN plug, two 470 Ω resistors and four wires

## 2. Connect the radio

> **Switch off the radio and the Pi first.** ACC pin 8 carries 13.8 V and destroys the Pi.

![Wiring: ACC pin 4 DATA 2 and pin 5 CLOCK go through 470 ohm to Pi pins 38 and 12. ACC pin 2 GND goes to Pi pin 14. ACC pin 6 CS is not connected. ACC pins 11 and 12 are joined with a plain wire. A USB cable goes from the radio to the Pi. Optional status LEDs, each through 470 ohm to GND on Pi pin 9: SCOPE on pin 15, LAN/WIFI on pin 13, BT on pin 11. Optional fan: PWM from pin 33 through a 2N7002 FET, tacho through 1 kilohm to pin 31.](images/wiring.svg)

- **USB cable:** CAT and sound, both ways. Always needed.
- **ACC cable:** the spectrum scope of the FTDX10 and FTDX101 only. You can leave it out and add it later.
  The FT-710 sends its scope over USB; for that, FTDI's libft4222 must be installed on the Pi.
- The drawing shows which pin goes where, not where the pins sit in the round plug. Use the numbers
  moulded in the plug or the drawing in the radio's manual. The solder side is the mirror image of the front.
- Before connecting the Pi, check with a multimeter that none of the three wires carries 13.8 V.
- **The same on every Pi:** one cable fits a Pi 3, 4, 5 and Zero 2 W. All wires go to the outer row.
- **Pi 3, 4 or Zero 2 W:** keep Pi pins 35 and 40 free; their audio port uses them.
- **The wizard shows the pins too,** in a table and on a drawing of the 40-pin header.

A table of all 13 pins is in the [README](../README.md#wiring-the-13-pin-acc-socket-to-the-pi-ftdx10ftdx101).

## 3. Install PiSCU-LAN

**With the SD card image,** if there is one in the [releases](https://github.com/PA5DJ/PiSCU-LAN/releases):
write it to the card with [Raspberry Pi Imager](https://www.raspberrypi.com/software/) (**Use custom**), put
the card in the Pi and connect the network cable. Switch on the radio and the Pi, and wait two minutes. One
image serves every Pi. Imager offers no OS customisation for it, and you need none: SSH can be switched on
later under [Network](#network). Without a network cable, as on a Zero 2 W, the Pi makes a
[Wi-Fi hotspot](../README.md#without-a-network-cable) after a few minutes.

**On an existing 64-bit Raspberry Pi OS:** log in on the Pi and run

```sh
curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo bash
```

It ends with a web address and a setup code.

## 4. The wizard

Open <http://piscu-lan.local> in a browser, or the address that the installer showed. If the name does not
work, look up the Pi's address in your router.

The Pi sends the browser on to HTTPS. Its certificate is made by the Pi itself, not by a company the
browser knows, so the browser warns once ("Your connection is not private" or similar). Choose to continue
(Chrome and Edge: **Advanced**, then **Continue to piscu-lan.local**; Firefox: **Advanced**, then **Accept
the risk**). The status page shows the certificate's SHA-256 fingerprint: it should match what the browser
shows for the certificate. HTTPS is needed for transmitting from the browser, because browsers give the
microphone only to secure pages.

![The start page of the setup](images/start.png)

With the SD card image there is no code, but the wizard is only open for the first 30 minutes after the Pi
starts. Too late? Unplug the Pi and plug it in again.

### Step 1: Radio

![Wizard, step 1: radio, audio and the settings for the radio's menu](images/wizard-radio.png)

1. Choose **Find the radio**. It fills in the model and the CAT rate.
2. Set your radio's menu as in the list.
3. Leave **Allow transmit audio** off if you only want to listen for now. You can switch it on later.

Keep the radio's VOX off: sound streams to the radio all the time, so VOX could key the transmitter.

### Step 2: Scope

![Wizard, step 2: the wiring of the scope](images/wizard-scope.png)

The wizard names the Pi it runs on and shows the wiring for it, as a table and on a drawing of the 40-pin
header.

Switch **Use the spectrum scope** off if the ACC cable is not connected.

### Step 3: Login

![Wizard, step 3: username and password](images/wizard-login.png)

This login is for the remote software and for the web interface. Use a password that you use nowhere
else: the SCU-LAN10 protocol hardly protects it.

A browser stays logged in for 30 days, also when the Pi restarts or updates. **Log out** ends it at
once; a new password ends every login of that user, except in the browser that changed it.

### Step 4: Network

![Wizard, step 4: cable and Wi-Fi](images/wizard-network.png)

With a cable and a router there is nothing to do: choose **Next**.

### Step 5: Finish

![Wizard, step 5: the values for the remote software](images/wizard-finish.png)

If you used the SD card image, open **Update** now, as the image can be older than the newest version.

## 5. Connect your software

Enter the values of the last step in Yaesu's SCU-LAN10 software, ShackAssistant or FT-Control:

| Field | Value |
|---|---|
| Host | the Pi's IP address |
| Port | 50000 |
| CAT, Audio, Scope | `auto`, or 50001, 50002 and 50003 |
| User, password | as chosen in the wizard |
| Format | PCM (16 kHz) |
| Send / receive buffer | 200 ms / 100 ms |

One client can be connected at a time. While someone has the radio under **Rig control** in
the browser, that page asks whether to accept the connection.
The README has a table of [what has been tested](../README.md#status).

**Do the first transmission into a dummy load,** and check that the log on the Status page says
"transmitting". Also set the radio's own TX TIME OUT TIMER.

## 6. The web interface

The menu has **Home**, **Rig control**, **Status** and **Configuration**. On a phone it is behind the ☰ key.
**Theme** chooses the colours: as the system, light, light grey, dark, slate, night (red) or high contrast. A
browser stays logged in for 30 days.

### Home

![Home page: radio, connection, transmitter and version, and a tile for each part](images/home.png)

The radio, who has it, whether it transmits, and the installed version. Each tile opens a part.

### Rig control

![Rig control: scope and waterfall, and below them the radio's controls](images/radio.png)

The radio in the browser: the scope, the VFO, bands, modes, filters, meters, sound and PTT. The page shows the radio
as soon as it opens, but you only operate it, and only see the scope, after **Start control**.

**Start control** takes the radio: a running connection of the remote software or over Bluetooth ends. When such
a program wants to connect after that, the page asks you to **Accept** or **Decline**. After **Accept**, or after 30
seconds without an answer, control, sound and FT8/FT4 in the browser stop and PiSCU-LAN only works as an SCU-LAN10. The
program may have given up by then: connect again. The sound comes on with it. **POWER** switches the
radio on or off (off asks first).

**Scope.** Click in the spectrum or the waterfall to tune there; the mouse wheel tunes in steps of **Step**. The red
line is where the radio is tuned, the grey band is the receive filter. **Span** and **CENTER** (CENTER, CURSOR or FIX)
set the radio's own scope. **⛶ Full screen** shows the panel alone on the whole screen, with the scope and waterfall
as high as the screen allows; Esc leaves it. The iPhone has no full screen for a web page, so it has no such key.

**Sound.** **SOUND** plays the radio's sound in the browser, **Volume** sets how loud. **MIC** opens the microphone
settings: which microphone, its gain and a level meter. **TEST** opens the microphone without transmitting: aim for
peaks around −6 dBFS. Browsers give the microphone only to a secure page, so open the page with HTTPS (see
[the wizard](#4-the-wizard)).

**Controls.** Under the scope, as on the radio:

- **Band**, and **Mode** with the radio's own modes, such as CW-L and CW-U, RTTY-L and RTTY-U.
- **VFO**: A/B, A=B, A⇄B and SPLIT. **Meters**: power, ALC, SWR, compression, drain current
  and supply voltage.
- **RF**: preamp (off, AMP1, AMP2), attenuator, IP+, and the internal tuner (below). The FTDX101 also has **ANT**.
- **Receive**: AF and RF gain, squelch, AGC, noise blanker and noise reduction.
- **Transmit**: power, mic gain, processor, monitor, VOX and EQ. **MIC SET**, **EQ SET** and **VOX SET** open the
  radio's menus for them.
- **Filter**: width, shift, notch, auto notch (AN, the radio's DNF), manual notch (MN) and the
  roofing filter. **Pitch** is the CW pitch. **↺** beside a slider puts it back to its standard value. The little window
  shows the sound as the radio hears it: the red line is the receive filter, the grey shape the roofing filter. The
  orange lines mark the pitch (P) in CW, and mark and space (M and S) in RTTY.
- **RIT/XIT**, and for FM **Duplex/Tone**.
- **PTT**: hold it, or the space bar, to transmit with the browser's microphone. Release it and the radio receives
  again; so does it when the page loses the focus or the link is lost, and after the longest transmission set under
  **Configuration**. PTT works only with **Allow transmit audio** on.

**High SWR.** Transmitting with an SWR of 3 or more shows a warning over the page. While you hold the page's PTT, a
bar runs down in 10 seconds; when it is empty and the SWR is still too high, the Pi stops the transmission. Release the
key and press it again to transmit once more. A tune by the internal tuner gives no warning. A transmission keyed at the
radio itself (its microphone, VOX or a key) gets the warning only: the Pi cannot stop that one. The guard works while
you have control on this page, not for the Yaesu software or a program over Bluetooth.

**Tuner.** **TUNER** switches the radio's internal tuner on and off, **TUNE** starts a tune: the radio transmits a
carrier for a few seconds and stops by itself; a second press stops it sooner. Switching the tuner on and **TUNE**
first ask:

![The question before the tuner transmits: Cancel, or Transmit and tune](images/radio-tune.png)

Using an external tuner or an amplifier, set them for this first: bypass or switch off the amplifier, and check the
antenna and the power. Switching off and stopping a tune never ask.

Keys and sliders that do nothing in the chosen mode are grey.

**FTDX101.** The panel fits itself to the model chosen under **Configuration**. For the FTDX101 it has a VFO, S meter,
gains and band keys for both receivers. **MAIN** and **SUB** choose which one the other keys and the filter window work
on; **DUAL** lets you hear both.

**Scope** above the picture shows the scope of **MAIN**, of **SUB** or of **BOTH**: side by side on a wide screen, else
one above the other. Each has its own span and mode, and a click tunes that receiver.

![Rig control for an FTDX101: the scopes of MAIN and SUB side by side](images/radio-ftdx101.png)

**FT-710.** It has no roofing filter to choose, and **MIC SET** has an **AUTO** input.

The panels for the FTDX101 and FT-710 follow Yaesu's CAT manuals and have not been tried on a real radio yet.

On a phone the VFO stays at the top and the other groups are tabs.

### Status

![Status page](images/status.png)

Shows whether the radio, the sound and the scope work, who is connected, the fingerprint of the HTTPS certificate,
and the log. **Restart the connection** ends a running connection and starts again.

### Configuration

All settings, each on its own tab: **Radio and ports**, **Network**, **Bluetooth**, **Users** and **Update**.

#### Radio and ports

![Settings page: radio, transmitting, scope and UDP ports](images/settings.png)

- **Radio:** leave the serial port on `auto`.
- **Transmitting:** after the longest transmission PiSCU-LAN switches the radio back to receive.
- **Scope:** switch it off if no ACC cable is connected. The drawing shows the pins of the ACC cable, the
  same on every Pi.
- **UDP ports:** control, CAT, audio and scope each have their own port. Change them only if you must, and
  enter the same ports in the remote software.
- **Start over:** **Reset to defaults** puts back the standard settings, removes all users and opens the
  wizard again in this browser. The radio cannot be used until the wizard is finished. The network settings,
  Bluetooth pairings and the address of the web interface stay. Note the setup code it shows: you need it if
  you are logged out before the wizard is finished.

#### Network

![Network page](images/network.png)

Set a fixed address for the cable or for each Wi-Fi network, and save several Wi-Fi networks in order of
preference. Choose the Wi-Fi country first.

When the Pi has no network for some minutes, it makes a Wi-Fi hotspot, `PiSCU-LAN-xxxx`, on which only this web
interface can be reached, at <http://10.42.0.1>. The password is `pisculan`, unless the file
`piscu-lan-hotspot.txt` on the SD card's `bootfs` partition gives another one. It goes away when there is a network
again. With saved Wi-Fi networks, and nobody on the hotspot, it goes away for a moment every few minutes to try them.

After a change of address this question stays in view until you answer it:

![The question whether to keep the new network settings](images/network-confirm.png)

Choose **Keep the new settings** within 3 minutes. If you do not, or if the new address does not work, the old
settings come back by themselves.

**Log in with SSH** switches SSH on or off, for a terminal on the Pi (`ssh pi@piscu-lan.local`). If the user
`pi` has no password yet (as in Raspberry Pi OS), it gets the password `pisculan`, which must be changed at the
first login.

#### Bluetooth

![Bluetooth page while a device is pairing](images/bluetooth.png)

Only in the menu when the Pi has Bluetooth. Raspberry Pi OS keeps Bluetooth blocked until the Wi-Fi country
is set; PiSCU-LAN unblocks it by itself. Gives a program the radio's CAT port as a serial port, without sound or scope. Switch it on, choose **Pair a
new device** and compare the codes.

#### Users

![Users page](images/users.png)

Up to 10 users. Each can connect and change all settings.

#### Update

![Update page](images/update.png)

Shows the installed version and the newest one on GitHub. When there is a newer one, it lists what it brings:
one line per change, newest first, with a link to all changes on GitHub. **Install the newest version** installs
it. Your settings stay. The connection is gone for a moment.

The Pi asks GitHub every 6 hours. When a newer version is ready, **Update** in the menu blinks orange.

A Pi follows the branch it was installed from: `main`, or a test branch such as `rig-control` when its image was
made from that branch. Its updates then come from that branch, until the branch is gone from GitHub; after that
from `main` again.

## 7. If something does not work

| Problem | Try |
|---|---|
| `piscu-lan.local` does not open | Use the Pi's IP address from your router |
| The setup is closed | Unplug the Pi, plug it in again and open the page within 30 minutes |
| The radio is not found | Switch the radio on. Try another USB cable: some only charge. Check CAT-1 RATE in the radio's menu |
| No scope | Check the link between ACC pins 11 and 12: without it the radio sends nothing. Then the wires to CLOCK, DATA 2 and GND |
| No scope on an FT-710 | Set SCU-LAN10 to ON in the radio's menu, and install FTDI's libft4222 on the Pi. The log says so when it is missing |
| The sound stutters | Use a network cable instead of Wi-Fi. The log on the Status page says on which side it stuttered |
| Bluetooth cannot be switched on | Update PiSCU-LAN. Or, on the Pi: `sudo rfkill unblock bluetooth` |
| No login on the Pi itself | Switch on SSH under Network and log in as `pi` with `pisculan` |
| The software does not log in | Check the username, password and ports on the Status page, and that nobody else is connected or has **Rig control** |
| The browser warns about the page | Normal once: the Pi's certificate is its own. Choose to continue (see [the wizard](#4-the-wizard)) |
| The microphone does not open | Open the page with `https://`, and allow the microphone when the browser asks |
| A page looks wrong after an update | Reload it with Ctrl+F5: a page left open keeps the old version |

For the scope there is a test on the Pi itself. It should show about 25 frames per second:

```sh
sudo systemctl stop piscu-lan
sudo /opt/piscu-lan/bin/piscu-acc-dump
sudo systemctl start piscu-lan
```

Do not open the Pi to the internet. Use a VPN to reach it from elsewhere.
