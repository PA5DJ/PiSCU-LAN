# Install PiSCU-LAN

From an empty SD card to the radio in your browser.

![Four steps: download, write the SD card, connect, open in the browser](images/install-overview.svg)

## Which Raspberry Pi do you have?

![Raspberry Pi 5 or 4: everything. Raspberry Pi 3 or Zero 2 W: the basics only, no FT8 and no FT4](images/install-which-pi.svg)

> [!WARNING]
> **A Pi 3 or a Zero 2 W cannot do FT8 and FT4.** They are good enough for the basics of PiSCU-LAN, but too slow for decoding. Do you want FT8 or
> FT4? **Use a Pi 4 or Pi 5.** On a Pi 3 or Zero 2 W the FT8 / FT4 page is not there at all.

A Pi 1, a Pi 2 and the first Zero do not work.

## Everything you need

| | What | Where |
|---|---|---|
| ⬇️ | **The image**, a file `piscu-lan-….img.xz` | **[Download it here](https://github.com/PA5DJ/PiSCU-LAN/releases)** |
| ⬇️ | **Raspberry Pi Imager**, to write the SD card | **[Download it here](https://www.raspberrypi.com/software/)** |
| 💾 | **SD card**, 8 GB or larger | Everything on it will be erased |
| 🔌 | **Power supply** for your Pi | |
| 🔌 | **USB A-B cable** | From the Pi to the radio. A Zero 2 W also needs a micro-USB (OTG) adapter |
| 🌐 | **Network cable** | From the Pi to your router. [No cable, or a Zero 2 W?](#without-a-network-cable) |

---

## Step 1: Download

1. Open the **[releases](https://github.com/PA5DJ/PiSCU-LAN/releases)**. Under **Assets** of the newest one, choose the file that ends in
   **`.img.xz`**. Do not unpack it.
2. Download **[Raspberry Pi Imager](https://www.raspberrypi.com/software/)** and install it.

![On the release page, under Assets: the file that ends in .img.xz](images/install-download.svg)

---

## Step 2: Write the SD card

Put the SD card in your computer and start **Raspberry Pi Imager**.

### 2.1 Choose your Raspberry Pi

![Imager, Device: choose your Raspberry Pi, then Next](images/install-imager-device.svg)

### 2.2 Choose the image

Scroll **all the way down** to **Use custom**, and choose the file from step 1.

![Imager, OS: scroll down to Use custom, choose the file, then Next](images/install-imager-os.svg)

### 2.3 Choose the SD card

![Imager, Storage: choose the SD card, then Next](images/install-imager-storage.svg)

### 2.4 Write

![Imager, Writing: Write, then I understand, erase and write, then wait for Write complete](images/install-imager-write.svg)

> [!NOTE]
> - Does Imager offer **Customisation**? Skip it: you set everything in the browser.
> - Windows may ask to **format** the card afterwards. Choose **Cancel**.

---

## Step 3: Connect

![First the card in the Pi, then the network cable, then the radio, and the power last](images/install-connect.svg)

1. Put the **SD card** in the Pi.
2. Connect the Pi to your **router**.
3. Connect the Pi to the **radio** with the USB cable, and switch the radio on.
4. Plug in the **power supply**. Wait **two minutes**.

> [!CAUTION]
> The cable for the spectrum scope goes to a plug that also carries 13.8 V, which destroys the Pi. Leave it out for now and add it later, with
> [the wiring](GUIDE.md#2-connect-the-radio) at hand.

---

## Step 4: Open it in your browser

### 👉 <http://piscu-lan.local>

The browser warns once, because the Pi makes its certificate itself. Choose **Advanced**, then **Proceed to piscu-lan.local**.

![The warning of Chrome: choose Advanced, then Proceed](images/install-warning.png)

The wizard opens. Choose **Start** and follow it: radio, scope, login, network.

![The start page of the wizard](images/start.png)

> [!IMPORTANT]
> Do this **within 30 minutes** after plugging in the Pi. Too late? Unplug it and plug it in again.

**Done?** Open **⚙**, **Configuration**, **Update** once, as the image can be older than the newest version.
Then go on with [the wizard explained](GUIDE.md#4-the-wizard) or [connect your software](GUIDE.md#5-connect-your-software).

---

## Without a network cable

For a Zero 2 W, or when there is no router nearby. Do steps 1 to 3 without the network cable. After a few minutes the Pi makes a Wi-Fi network of
its own.

![Join the Wi-Fi network PiSCU-LAN-xxxx with password pisculan, then open 10.42.0.1](images/install-hotspot.svg)

1. On your phone or computer, join **`PiSCU-LAN-xxxx`**.
2. The password is **`pisculan`**. "No internet"? Stay connected.
3. Open **<http://10.42.0.1>** and continue past the browser's warning. In step 4 of the wizard, set your country and add your own Wi-Fi.
4. The Pi's Wi-Fi network goes away. Join your own Wi-Fi again and open <http://piscu-lan.local>.

If the Pi could not join your Wi-Fi, for example because of a wrong password, its own network comes back and the page says why.

<details>
<summary>A password of your own for this Wi-Fi network</summary>

The password is the same for everybody, so somebody nearby could get to the wizard before you. To prevent that, make a text file
`piscu-lan-hotspot.txt` on the SD card's `bootfs` partition with a password of your own (8 to 63 characters) before the first start.

</details>

## If something does not work

| What you see | What to do |
|---|---|
| `piscu-lan.local` does not open | Wait another minute. Still nothing? Look up the address of `piscu-lan` in your router and open that. |
| The wizard is closed | The 30 minutes are over. Unplug the Pi and plug it in again. |
| No network `PiSCU-LAN-xxxx` | It comes only when the Pi has no other network. Take out the network cable and wait a few minutes. |
| No **FT8 / FT4** in the menu | You have a Pi 3 or Zero 2 W. FT8 and FT4 need a Pi 4 or Pi 5. |
| The SD card is not in Imager's list | Take it out, put it back, and check the lock on the side of an adapter. |
| A screen on the Pi asks for a new user | Ignore it. |

More in [the guide](GUIDE.md#7-if-something-does-not-work).

## On an existing Raspberry Pi OS

For those who know their way around a terminal. This needs the 64-bit version; Lite is enough. Log in on the Pi and run:

```sh
curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo bash
```

At the end it shows a web address and a setup code. Open the address in a browser.
