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

- Raspberry Pi 5 or 4, or for the basics **without FT8 and FT4** a Pi 3 or Zero 2 W ([which Pi](../README.md#which-raspberry-pi)), with its own power supply (Pi 5: 5 V, 5 A) and an SD card of 8 GB or larger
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

**[Step by step, with pictures](INSTALL.md):** downloading, writing the SD card, and the first start, with or without a network cable. It also has the
installer for an existing Raspberry Pi OS.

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
else: the SCU-LAN10 protocol hardly protects it. The eye in a password field shows what you type, here and on the other pages.

A browser stays logged in for 30 days, also when the Pi restarts or updates. **Log out** ends it at
once; a new password ends every login of that user, except in the browser that changed it.

### Step 4: Plugins

![Wizard, step 4: what do you want to use?](images/wizard-plugins.png)

For the remote software alone you need nothing here: choose **Next**. Otherwise switch on what you want, such as Rig control in the browser, the logbook or an antenna switch. What a plugin
needs to know is beside the list; you can also do that later, under **Configuration**, **[Plugins](#plugins)**.

### Step 5: Network

![Wizard, step 5: cable and Wi-Fi](images/wizard-network.png)

With a cable and a router there is nothing to do: choose **Next**.

### Step 6: Certificate, if you want

![Wizard, step 6: the certificate](images/wizard-certificate.png)

This takes the browser's warning away, and Chrome and Edge can then install PiSCU-LAN as an app. It takes about five minutes: follow
[the steps with pictures for each device](CERTIFICATE.md). Or choose **Skip**: everything works without it, and you can do it later under
**Configuration**, **Certificate**. On the hotspot of the Pi, do it later: the certificate is made for the address on your own network.

### Step 7: Finish

![Wizard, step 7: the values for the remote software](images/wizard-finish.png)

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

The menu has **Home** and each [plugin](#plugins) that is on, such as **Rig control**, **FT8 / FT4** and **Logbook**. The gear **⚙** opens **Status**,
**Logs**, **Logbook settings**, **Configuration**, **Shut down or restart** and **Log out**. On a phone the menu is behind the ☰ key.

**Theme** chooses the colours: as the system, light, light grey, dark, slate, night (red) or high contrast. A
browser stays logged in for 30 days.

**Switching the Pi off.** Choose **⚙**, **Shut down or restart**, **Shut down** before you take the power off. If the power goes while the Pi writes to its SD card, the card can be damaged and the Pi may not start
any more. Wait until the green light on the Pi has stopped flashing; on a Pi 5 it turns red. To start again, give the Pi power again; a Pi 5 that kept its power starts with its own button. It is not possible while the radio
transmits or an update runs.

**On the desktop or home screen.** PiSCU-LAN has an icon for a shortcut: in Chrome or Edge look in the menu for a shortcut or for installing the site,
on an iPhone or iPad choose **Share**, **Add to Home Screen**. Browsers offer the full installation as an app only with
[a certificate that you install](#without-the-browsers-warning-and-as-an-app).

On a computer each page fits in the window: lists and maps take the room there is, and in a small window the whole page becomes smaller. On Rig control
the scope becomes lower first, and in full screen the keys become larger. FT8 / FT4, the logbook, the antenna switches and Plugins keep their size, and scroll when they are higher than the window.

### Home

![Home page: radio, connection, IP address, transmitter and version, and a tile for each part](images/home.png)

The radio, who has it, the Pi's own IP address (two with both a cable and Wi-Fi), whether it transmits, and the installed version. Each tile opens a part.

### Rig control

![Rig control: scope and waterfall, and below them the radio's controls](images/radio.png)

Switch it on under **Configuration**, [**Plugins**](#plugins).

The radio in the browser: the scope, the VFO, bands, modes, filters, meters, sound and PTT. The page shows the radio
as soon as it opens, but you only operate it, and only see the scope, after **Start control**.

**Start control** takes the radio: a running connection of the remote software or over Bluetooth ends. When such
a program wants to connect after that, the page asks you to **Accept** or **Decline**. After **Accept**, or after 30
seconds without an answer, control, sound and FT8/FT4 in the browser stop and PiSCU-LAN only works as an SCU-LAN10. The
program may have given up by then: connect again. The sound comes on with **Start control**. **POWER** switches the
radio on or off (off asks first).

FT8 / FT4, Logbook, the plugins, Logs and Logbook settings keep control and the sound going. Opening another page ends them, so that
is asked first; you can also open it in a new tab.

**Scope.** Click in the spectrum or the waterfall to tune there; the mouse wheel tunes in steps of **Step**. Or drag
sideways over it, with the mouse or a finger: in CENTER the picture goes along, in CURSOR and FIX the red line. The red
line is where the radio is tuned, the grey band is the receive filter. **Span** and **CENTER** (CENTER, CURSOR or FIX)
set the radio's own scope. Drag the bar under the scope for a higher or lower one; double-click it for the standard
height. Each browser keeps its own. **⛶ Full screen** shows the panel alone on the whole screen, with the scope and waterfall
as high as the screen allows, or as high as you drag them with the same bar; the keys below take the rest. Esc leaves it. The iPhone has no full screen for a web page, so it has no such key.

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

On a phone everything is under a tab: **Scope**, **Band**, **RX**, **Filter**, **TX**, **Meters** and **Log**. Only the control keys, the frequencies with
the S meter, and the PTT at the bottom stay in sight. The scope fills its tab. **Volume** is under **RX**; the keys for the VFOs are under **Band**.

#### Log a QSO

**LOG QSO**, at the right of **Start control** (on a phone: the **Log** tab), opens a panel under the radio's controls:

![The panel to log a QSO, with what was worked before](images/radio-log.png)

- Time, band, frequency and mode follow the radio. They stop doing so when you change them; **Track Time** and
  **Track the radio** switch that back on.
- While you type the callsign, the list shows the stations worked before that begin like it. Above the fields are the
  distance, the short and long path (SP and LP), and whether the station is new, or new on this band.
- With a [QRZ login](#logbook-settings) name, QTH and locator are filled in by themselves, or with the magnifying glass.

The panel needs a [logbook](#logbook).

### FT8 / FT4

![FT8: waterfall, band activity, the QSO going on and the messages to send](images/digi.png)

Switch it on under **Configuration**, [**Plugins**](#plugins). A trial, for a Pi 4 or later. The Pi decodes and makes the signals itself, so you need no WSJT-X and the sound need not be good
enough to reach your browser. It looks and works much like WSJT-X. Drag the bar under the waterfall for a higher or lower one; double-click it for the standard height.
**Callsigns in waterfall** puts the callsign of each decoded station along its signal, in the colours of the lists. On a computer **VERTICAL** puts the waterfall upright at the
left (**L**), then at the right (**R**), and then horizontal again. Upright it has the frequency from top to bottom and the newest at the left; then the bar beside it makes it wider. The browser keeps all three.

![FT8 with the waterfall at the left and the callsigns in it](images/digi-vertical.png)

**Before you start:**

1. Make a [logbook](#logbook): your callsign and locator come from it. Without one you can only receive.
2. Press **Start control**, then **FT8** or **FT4**, and choose the band under **Go to…**. That also sets the radio to DATA-U.
3. For transmitting, **Allow transmit audio** must be on under [Configuration](#radio-and-ports). If the page says that the radio
   takes its DATA sound from another input, press **Set DATA MOD to USB**.
4. The first time, transmit into a dummy load. Turn **TX audio** up until the ALC meter just starts to move, and no further.

**Making a QSO.** Double-click a message to answer that station; that also enables transmitting. To call CQ, press **Tx 6** and
**ENABLE TX**. The messages then follow each other by themselves. After RR73 or 73 the page asks to log the QSO, or logs it by
itself with **Log without asking**. **Answer the first caller to my CQ** goes on by itself with a station that comes back to
you. Double-click another station and it goes over to that one at once, also in the middle of a transmission.

**The messages Tx 1 to Tx 6** can be changed by typing in them: **APPLY** or Enter uses the text, also while it is on the air. The key
in front sends that message next. **Free text** goes out instead of 73.

**Frequencies.** A click in the waterfall sets what **Click sets** says; the right mouse button always sets TX, and Ctrl with a
click sets both. **Hold TX frequency** keeps TX where it is when you answer a station. You can move TX while transmitting.

**Stopping.** **HALT TX** or Esc takes the radio off the air at once. Transmitting also stops when the page closes or the link is
lost, at too high an SWR, and when the countdown beside **LOG QSO** reaches zero: 3 minutes without a step in the QSO or
something you do. Decoding goes on until you press **STOP**.

**SETTINGS** has the runaway timeout (1 to 30 minutes), the TX delay (200 to 500 ms, for an amplifier or relay that needs time), and
whether name and QTH from QRZ.com go into the logbook too.

**COLOURS.** A message gets the colour of the first kind in the list that fits: to me, new DXCC, new callsign, CQ and so on. New means: not in
the logbook in use. Each kind can be switched on or off, moved, and given another colour.

**PSK Reporter.** **PSK REPORTER** opens the map of who hears you on this band. **Report what I hear to PSK Reporter** sends what the Pi
decodes to that public website, with your callsign and locator. It is off until you switch it on.

### Logbook

![The logbook page](images/logbook.png)

Switch it on under **Configuration**, [**Plugins**](#plugins).

The QSOs in the logbook in use. **Customize Layout** chooses which columns there are and in what order; each browser keeps its own. Click a heading to sort, and a QSO to choose it. The boxes in front, or Ctrl or Shift with a click, choose more. The first time the
page asks for a name, callsign and locator to make a logbook.

- **File, Local:** make, load or remove a logbook on the Pi, for example one for each callsign.
- **File, Network Logbook…:** the logbooks on your database servers, see below.
- **Station Setup:** the callsign, locator and operator of this logbook. For a logbook of ShackAssistant it is ShackAssistant's own
  station setup, for every computer that uses it.
- **Import** reads an ADIF file. QSOs that are already there are skipped.
- **Export…** asks for the format: **Standard ADIF**, or **ShackAssistant**, which leaves out the end times because ShackAssistant takes
  those for the time of the QSO.

![The window to export a logbook, with the choice of format](images/logbook-export.png)

**Changing QSOs.** **Edit QSO** has all the fields of ShackAssistant, among them contest, satellite, parks and islands, and the QSL
card. With more QSOs chosen it is **Bulk Edit**: only the fields with a tick are changed, in all of them. A tick with an empty field empties it.

**The right mouse button** on a QSO opens a menu for the chosen QSOs:

![The menu for a QSO](images/logbook-menu.png)

- **Quick Confirm Received** and **Quick Confirm Sent:** a QSL card, with how it came or went.
- **SWL Card Received…:** only in a logbook of ShackAssistant.
- **Update DXCC Information** and, with a [QRZ login](#logbook-settings), the name or the station from QRZ.com. These write over what is there.
- **Upload to…:** sends them to a service that is on under [Uploads](#uploads), also QSOs that were logged before.
- **Edit**, **Export to ADIF…** and **Delete**, for the chosen QSOs only.

#### Network Logbook

![The logbooks on two servers](images/logbook-network.png)

For ShackAssistant's network logbooks. First add the server under [Logbook settings](#logbook-settings). The window then shows
the logbooks of all your servers.

- **Open** works in that logbook. What you log, change or delete goes to the server at once, and what others do there
  shows up here within seconds.
- The Pi keeps a copy, so you can go on while the server is away; the page says how many QSOs wait.
- **Remove copy** only removes the copy on the Pi. On the server nothing is removed.
- **New logbook…** makes one on that server, that ShackAssistant can open too. The account needs the right to create databases.
- **Contest** logbooks cannot be opened here, because ShackAssistant hands out their serial numbers.

#### Uploads

**Uploads…** sends each QSO on to other services, right after logging. Switch on what you use:

| Service | What it needs |
|---|---|
| QRZ.com | the API key of your logbook there, and a paid subscription |
| Club Log | a token that you make at Club Log: **Settings**, **API**, **Create token** |
| eQSL.cc | your password, and the QTH nickname if you have more than one |
| HRDLog.net | your upload code |

By itself the Pi only uploads what is logged on the Pi: not what you import, nor what was logged before you switched a service on. Those you can
send with the right mouse button in the list. Without internet the QSOs wait. When a service refuses a QSO or the login, the logbook page says so, with **Try again** and **Skip**.
Does another program upload the same QSOs? Then leave the service off here.

### Logbook settings

![Logbook settings: the QRZ.com login and the database servers](images/logbook-settings.png)

Under the gear.

- **QRZ.com login:** for looking up callsigns. Without a QRZ XML subscription you only get the name and part of the address.
- **Network Logbook:** the MySQL or MariaDB servers with ShackAssistant's logbooks. Fill in the same as in ShackAssistant, and
  use **Test connection**. The connection is not encrypted: use it on your own network or through a VPN only.

Saved passwords are never shown again. Whoever has the SD card can read them, so use passwords that you use nowhere else.

### Logs

![The logs page](images/logs.png)

Under the gear: what PiSCU-LAN did, newest first, also from before a restart. Choose a subject, such as **Uploads** or **FT8 / FT4**, search, show
**Only problems**, or **Download** it to send along with a question.

### Status

![Status page](images/status.png)

Shows whether the radio, the sound and the scope work, who is connected, the fingerprint of the HTTPS certificate, the temperatures in the Pi, the fan and its speed,
and the log since the start; older lines are under [Logs](#logs). **Restart the connection** ends a running connection and starts again.

### Configuration

Under the gear. All settings, each on its own tab (on a wide window the tabs are on the left): **Radio and ports**, **Network**, **Certificate**, **Time (NTP)**, **Bluetooth**, **Plugins**, **Users** and **Update**.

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
  the time server, Bluetooth pairings and the address of the web interface stay. Note the setup code it shows: you need it if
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

#### Certificate

##### Without the browser's warning, and as an app

The Pi makes its certificate itself, so a browser warns about it and does not offer to install PiSCU-LAN as an app. You can leave that as it is:
everything works. If you want it otherwise, follow **[the steps with pictures for each device](CERTIFICATE.md)**. In short, go to **Configuration**,
**Certificate** and, in this order:

1. Choose **Make the certificate**. The page shows when it was made. Nothing else changes yet.
2. Choose **Download the certificate** and install it on each computer or phone that you use. The page tells how, for Windows, Mac, iPhone, iPad and
   Android. On Windows, compare the thumbprint that Windows shows with the one on the page.
3. Choose **Use it from now on**. Close all windows of the browser and open `https://piscu-lan.local` (not the short name or `http://`).

Chrome and Edge then offer to install the app: with the key **Install PiSCU-LAN as an app** on the same page, or in the address bar.

- The certificate can only be used for this Pi: its name and the address it had. The key it was signed with is thrown away.
- A device on which you did not install it warns once more, as it did the first time.
- It is valid for a little over two years. Make and install a new one before that, or when the Pi gets another name.
- Only Windows has been tried, with Chrome and Edge. Firefox on Windows and Mac normally uses the same list of certificates.
- To undo it on Windows: open **Manage user certificates**, **Trusted Root Certification Authorities**, **Certificates**, and delete
  **PiSCU-LAN** with the name of your Pi.

#### Time (NTP)

![The clock of the Pi, and the time server](images/time.png)

The Pi's clock and where it got the time. With internet there is nothing to do. Without it, fill in a time server (NTP) of your own, for example your
router, or choose **Use the time of this device**. FT8 and FT4 need the time right within a second.

#### Bluetooth

![Bluetooth page while a device is pairing](images/bluetooth.png)

Only in the menu when the Pi has Bluetooth. Raspberry Pi OS keeps Bluetooth blocked until the Wi-Fi country
is set; PiSCU-LAN unblocks it by itself. Gives a program the radio's CAT port as a serial port, without sound or scope. Switch it on, choose **Pair a
new device** and compare the codes.

#### Plugins

![The plugins, each with its switch](images/plugins.png)

Extras that come with PiSCU-LAN, off until you switch them on. Plugins of others cannot be loaded. Without any of them PiSCU-LAN does
what an SCU-LAN10 does: it gives the radio to the remote software, and this web interface is only for the status and the settings.

- **Rig control**, the radio in the browser: see [Rig control](#rig-control).
- **Logbook**, for your QSOs: see [Logbook](#logbook). Off, it uploads nothing and takes no QSOs; what is in it stays.
- **FT8 / FT4**, on a Pi 4 or later: see [FT8 / FT4](#ft8--ft4). It needs Rig control and the logbook, which go on with it and cannot go off before it.
- **Antenna Genius**, of 4O3A.
- **Antenna Meister**, of PA5DJ.
- **Rotator**, with a Yaesu GS-232 interface or PathFinder over the network, and a map of the propagation that also works without a rotator.
- **Amplifier**, an SPE Expert 1.3K-FA, 1.5K-FA or 2K-FA on a USB port of the Pi.
- **HAM4LIFE Dashboard**, which shows your station live on [dashboard.ham4life.com](https://dashboard.ham4life.com). It has no page of its own.

The list has a switch for each plugin; choose its name for what it does now and its settings beside the list. For an antenna switch choose **Search** there, and then the switch it found; or type its address. Tick
**It asks for a password** if the switch has one, choose the port that this radio is on, and **Save**. A plugin that is on has its own page, in the menu at the top and
on the home page. Going there does not end rig control.

A Pi that was in use before Rig control, the logbook and FT8 / FT4 were plugins keeps them on after the update. The antenna switches and the
rotator work without Rig control too.

![The page of the Antenna Meister](images/plugin-meister.png)

The page works as Station Manager:

- **Control.** The connection, the frequency of the radio, the state of the antenna, and the two ports with their antennas. The port of this radio is orange and the
  antenna in use blue, or red when it is the failsafe antenna. In **AUTOMATIC** the antenna follows the radio, also without a web page open. Press it for **MANUAL** and choose the
  antenna yourself; pressing the one in use switches it off. Press the other PORT when this radio is on that one.
- **SWAP A↔B** (Antenna Meister) changes the antennas of the two ports over and puts both on MANUAL, so the radio on the other port too. It asks first. Switch AUTOMATIC on again for each port afterwards.
- **Settings.** The name, bands and antennas, and for the Antenna Meister the band outputs, a slave and the failsafe; for the Antenna Genius the in-band port and band protection.
  These are in the switch itself. So PiSCU-LAN first shows what will change, and only writes it when you agree.

  ![The bands that each antenna is for](images/plugin-antennas.png)

- **Failsafe.** The antenna to use when the other port has yours, or outside the bands. The Antenna Meister does this itself. For the Antenna Genius PiSCU-LAN does it,
  as Station Manager does.
- **BCD controller.** The one of Station Manager, on a USB port of the Pi: it gets the band as a number from 0 to 15.
- **Log.** What PiSCU-LAN and the switch say to each other.

How the antenna follows:

- The Antenna Meister is told the frequency when the band changes, and chooses itself: the first antenna with TX ticked for the band.
- For the Antenna Genius PiSCU-LAN chooses: the first antenna with RX ticked for the band. Without one, or outside the bands, the antenna stays as it is.
- An antenna that the other port uses is not taken. It switches when that antenna is free.
- In split, the frequency that you transmit on counts.

PiSCU-LAN asks the radio whether it transmits before it switches anything, and does nothing when the radio transmits, tunes or gives no answer. That also goes for the keys on the page, for
writing settings in the switch and for the BCD controller. While another program has the radio (the Yaesu software, or one on Bluetooth) PiSCU-LAN only hears what this program asks the radio. If
it does not ask for the frequency, or whether the radio transmits, nothing switches; the page says so. PiSCU-LAN cannot prevent that someone keys the radio at the same moment, with a
microphone or a key. And in AUTOMATIC the Antenna Meister also switches by itself, as soon as the other port gives an antenna free. For both, the PTT line has to go through the antenna switch.

Do not let Station Manager switch the same port automatically at the same time. The password goes over your network unencrypted, because the switches know
nothing else: do not use one that you use elsewhere. An Antenna Meister takes four programs at the same time; PiSCU-LAN is one of them.

##### Rotator

![The page of the rotator, while it turns](images/plugin-rotator.png)

Under **Configuration**, **Plugins**, choose **Rotator**:

1. Choose the **connection**:
   - **USB port, Yaesu GS-232**: an interface that speaks GS-232A or GS-232B, such as PathFinder, on a USB port of the Pi. Choose its **serial port** (that of the radio is not in the list), and the **speed**
     that is set in the interface, usually 9600 baud.
   - **PathFinder, over the network (TCP)**: PathFinder's server on Linux, or its Windows program with the TCP server on. Fill in its **address**, the **TCP port** (7373) and the **password**.
   - **No rotator, only the map**: for the [propagation](#propagation) with a fixed antenna.
2. Choose the **range** that is set in the interface. For 360° also say where the **end stop** is.
3. Tick **It also has elevation** if it has; PathFinder over the network says so itself. **Stay out of a sector** is for a mast or something else in the way.
4. The **locator** is the middle of the map: without one it is that of your logbook.
5. Switch it on, and choose **Save**. From then on PiSCU-LAN keeps itself connected, also after a restart; the page says **Connected** or **Disconnected**. Switch the plugin off to
   leave the rotator to another program.

On its page:

- **The compass** has the world around your own station, so every place is in its real direction; the edge is the other side of the earth. Each ring is 5000 km. The red arrow is where the antenna
  points, with the [beamwidth](#propagation) of the antenna on it, and the dashed line where it turns to. The dark part is the night; the slider **Greyline** under the map makes it lighter, or takes it away. Press a place to turn there, over the short path.
- **Full map** shows the whole world flat, and **Compass** goes back. A direction is a curved line there, as it is over the earth. Press a place to turn there. On a phone, slide the map sideways.
- **Map** chooses between the **World map**, which is on the Pi, and **OpenStreetMap**. At this size that one has no borders or names of countries. OpenStreetMap needs internet on the device
  you look with: the browser gets the map from openstreetmap.org, which then sees its internet address. Without internet you get the world map. The choice is kept per browser.
- **Callsign or locator** shows a station on the map, with a key for the short path and one for the long path. For a callsign PiSCU-LAN asks QRZ.com, with the login from your logbook.
- **Presets** are keys with a name and an azimuth of your own.
- **Turn** goes to the azimuth that you type. It goes on when you close the page. With 450° it takes the shortest way through the overlap.
- **Left** and **Right** turn as long as you hold them, with the mouse, a finger, or the space bar. They also stop when the page loses its connection with the Pi, after about a second.
- **STOP** always works, also while something else is going on. Without a connection with the rotator it cannot: use its own control box then.

PiSCU-LAN stops the rotator by itself when it does not move for 12 seconds though it should, when it comes near the sector to stay out of, and when the connection ends.

**Over the network** it cannot do that when the network itself fails: a rotator that turns then goes on. Use PathFinder itself to stop it; the page says so. PathFinder's Windows program takes one
connection at a time, so PiSCU-LAN and the Android app push each other out, again and again: switch the plugin off while you use the app. PathFinder's Linux server says 0° when its rotator does not answer; PiSCU-LAN does not believe a sudden jump to 0°, but
right after connecting it cannot tell. Azimuth and elevation go one after the other. The password goes over your network unencrypted.

When the rotator does not
say where it is, the last direction turns grey and nothing new starts. The rotator never turns by itself, and it can turn while you transmit, unless you tick **Do not start turning while
the radio transmits**.

These are no replacement for the end stops of the rotator itself: a command of another program, or the keys on the control box, are not checked. First try it where you can see the antenna.

###### Propagation

![The full map with the propagation](images/plugin-rotator-map.png)

The colours over the map show where you have a chance to be heard: **good**, **fair**, **small** or **none**. The Pi works that out with VOACAP, without internet. It is the average for this month, not a
measurement of today: it does not know whether the band is open now.

1. Open **Antennas** under **Propagation** and choose **Add an antenna**: the kind, power, height, bands and so on. Tick **It is on the rotator** when it is; otherwise fill in the direction it radiates to. The **beamwidth** of an antenna on the rotator is only for the drawing.
2. **Band** and **Mode** are on **Follow Radio**, or choose them yourself. That changes nothing at the radio. There is no forecast for 160 and 6 m.
3. **Hour** is now, or an hour of the day in UTC. **Path** is the short or the long one.

First a rough map comes, and then a finer one; on a Pi 3 or Zero 2 W that can take a while. With the antenna on the rotator the map follows where it points, and while it turns to a heading it already shows that
one. The slider **Propagation** makes the colours lighter; all the way to the left the Pi does not work them out. For a place that you press or look up, the chance is told in words.

##### Amplifier

![The page of the amplifier, while it transmits](images/plugin-amplifier.png)

For an SPE Expert 1.3K-FA, 1.5K-FA or 2K-FA. Its status was read from a real 1.3K-FA on a Windows PC; the keys were tried with a stand-in only, and nothing yet on a Raspberry Pi. The older 1K-FA does not work.

1. Put the amplifier in STANDBY, make sure that nobody transmits, and close SPE's own program.
2. Connect its USB cable to the Pi. Under **Configuration**, **Plugins**, choose **Amplifier**, and then its **serial port**. Leave the speed at 115200 baud.
3. Stay at the amplifier, switch the plugin on, and choose **Save**. On a Pi the control lines of a serial port go high for a moment when it opens, and those can switch this amplifier. Does it do anything
   odd? Switch the plugin off again, and tell us.

The page shows the power (the highest of the last two seconds), the SWR before and after the tuner, voltage, current and temperature, with warnings and alarms in words. The keys:

- **STANDBY** and **OPERATE**. STANDBY also works while you transmit.
- **Next** goes to the next power level, antenna or input, as the key on the amplifier does; the arrows go to another band.
- **TUNE** is the key of the amplifier. It may then ask for a carrier: do that yourself.

The same meters and keys can be under Rig control: the key **AMPLIFIER** there shows and hides them, also in full screen. On a phone they are on the tab **Amp**.

![The amplifier under Rig control](images/radio-amplifier.png)

Nothing happens by itself: PiSCU-LAN never chooses OPERATE or TUNE, also not after a restart. Each press is sent once; when the amplifier does not change, the page says so. While something transmits only STANDBY works,
and while the amplifier shows its menu too, because the keys mean something else there. The amplifier's own protections stay as they are. It cannot be switched on or off from the page.

##### HAM4LIFE Dashboard

![The settings of the HAM4LIFE Dashboard](images/plugin-dashboard.png)

Shows your station live on [dashboard.ham4life.com](https://dashboard.ham4life.com), without a PC with the Web Dashboard Feeder.

1. Make an account on the website, with your callsign, a feed and an API key, and activate the feed there: until then the status here says ON AIR, but nobody sees it.
2. Under **Configuration**, **Plugins**, choose **HAM4LIFE Dashboard**. Fill in the **Feed ID** and the **API key**, switch it on, and choose **Save**. The status there says what was sent, and when.

It sends the frequency, band, mode (FT8 or FT4 while those run on the Pi) and model of the radio, and the callsign, operator, locator and location of the [logbook](#logbook) in use. With it goes the last callsign
you logged, for a day. **Everybody can see that on the website**; the locator with the location, and the last callsign, can be left out. Changes go at most once in the time that you choose, and a new QSO at once.

While the radio is off nothing is sent, and the website shows OFF AIR after about five minutes. The Pi keeps the API key and never shows it again. Use a feed ID for one feeder only: when the Windows feeder sends to the
same one, they overwrite each other.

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
from `main` again. To go to `main` yourself, log in with [SSH](#network) and run the installer once more:

```sh
curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo PISCU_BRANCH=main bash
```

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
| No **FT8 / FT4** in the menu | It needs a Pi 4 or later |
| FT8 says that the decoder is not installed | Connect the Pi to the internet and run the update again |
| FT8 decodes nothing | Check the time under **Configuration**, **Time (NTP)**, and that the radio is in DATA-U |
| FT8 transmits without power | Press **Set DATA MOD to USB** if the page shows it, and turn **TX audio** up |
| QSOs are not uploaded | The logbook page and **Logs**, **Uploads** say why |
| The database server refuses the login | The account must be allowed to log in from the Pi's address, not only from your computer's |
| The antenna does not follow the radio | Look at the page of the plugin: it must say AUTOMATIC and connected, with the right port. The line under **Antenna status** says what it waits for |
| The antenna switch is not found or refuses | Type its address under **Configuration**, **Plugins**, and tick **It asks for a password** if it has one |
| A page looks wrong after an update | Reload it with Ctrl+F5: a page left open keeps the old version |

For the scope there is a test on the Pi itself. It should show about 25 frames per second:

```sh
sudo systemctl stop piscu-lan
sudo /opt/piscu-lan/bin/piscu-acc-dump
sudo systemctl start piscu-lan
```

Do not open the Pi to the internet. Use a VPN to reach it from elsewhere.
