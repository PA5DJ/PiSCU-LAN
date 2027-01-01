# No browser warning, and PiSCU-LAN as an app

The Pi makes its HTTPS certificate itself, so the browser warns about the page. This guide takes that warning away. Chrome and Edge can then also
install PiSCU-LAN as an app. It takes about five minutes, and you only need it if you want this: without it everything keeps working.

Steps 1, 2, 4 and 5 are the same everywhere. **Step 3 is different for each device:**

| Your device | Step 3 | |
|---|---|---|
| **Windows**, with Chrome or Edge | [Install it in Windows](#3-install-it-in-windows) | ✅ Tried |
| **iPhone or iPad** | [iPhone and iPad](#iphone-and-ipad) | ✏️ Not tried |
| **Android** | [Android](#android) | ✏️ Not tried |
| **Mac** | [Mac](#mac) | ✏️ Not tried |
| **Linux**, with Chrome | [Linux](#linux) | ✏️ Not tried |
| **Firefox** on a computer | [Firefox](#firefox) | ✏️ Not tried |

You make the certificate once, and install that same one on each device. Do the steps in this order, on the device where you want it. The red frames
show where to click.

## 1. Make the certificate

Open PiSCU-LAN, go to **Configuration**, **Network** and scroll to **Without the browser's warning, and as an app**. The same keys are in step 5 of
the wizard, when you set the Pi up.
Choose **Make the certificate**.

![The key Make the certificate](images/certificate-make.png)

## 2. Download it

The page shows when the certificate was made. Choose **Download the certificate**.

![The key Download the certificate](images/certificate-download.png)

## 3. Install it in Windows

**3.1** Open the downloaded file, `piscu-lan.crt`. Choose **Install Certificate…**

![The certificate, with the key Install Certificate](images/certificate-windows-open.png)

**3.2** Choose **Current User**, then **Next**.

![Current User is chosen](images/certificate-windows-user.png)

**3.3** Choose **Place all certificates in the following store**, then **Browse…** Do not let Windows select the store: it takes the wrong one.

![Place all certificates in the following store is chosen](images/certificate-windows-store.png)

**3.4** Choose **Trusted Root Certification Authorities**, then **OK**.

![Trusted Root Certification Authorities is chosen](images/certificate-windows-browse.png)

**3.5** Check that the store is filled in. Choose **Next**.

![The store is filled in](images/certificate-windows-store2.png)

**3.6** Choose **Finish**.

![The summary, with the key Finish](images/certificate-windows-finish.png)

**3.7** Windows asks whether you are sure. Compare the **thumbprint** with the one on the page of PiSCU-LAN, under **Windows, for Edge and
Chrome** (see the picture at step 4). Yours differs from the one in these pictures. Choose **Yes** only if the two are the same.

![The question of Windows, with the thumbprint](images/certificate-windows-warning.png)

## 4. Let the Pi use it

Go back to the page of PiSCU-LAN and choose **Use it from now on**. The browser asks whether you installed the certificate: choose **OK**.

![The thumbprint, and the key Use it from now on](images/certificate-use.png)

## 5. Open the browser again

The page says that the Pi uses the certificate now.

![The Pi uses it now](images/certificate-used.png)

Close **all** windows of the browser and open `https://piscu-lan.local`, or the name of your own Pi as the page shows it. The warning is gone.

## 6. Install the app, if you want it

Go to **Configuration**, **Network** again and choose **Install PiSCU-LAN as an app**. The key is there only when the browser offers it.

![The key Install PiSCU-LAN as an app](images/certificate-app.png)

## Step 3 on other devices

> [!NOTE]
> **These pictures are drawings.** The steps come from the makers' own instructions and programs, but nobody has tried them with PiSCU-LAN yet. Names can differ a
> little on your device. Did it work, or not? Please [tell us](https://github.com/PA5DJ/PiSCU-LAN/issues).

Do steps 1 and 2 first, on the device itself. Afterwards go on with [step 4](#4-let-the-pi-use-it). If the Pi uses the certificate already, go to
[step 5](#5-open-the-browser-again).

### iPhone and iPad

![iPhone: download in Safari, open Profile Downloaded in Settings, Install, then switch it on under Certificate Trust Settings](images/certificate-iphone.svg)

1. Open PiSCU-LAN in **Safari** and choose **Download the certificate**. Allow the download if Safari asks.
2. Open **Settings** and tap **Profile Downloaded**. Do this within 8 minutes: after that the iPhone throws the download away.
3. Tap **Install** at the top right and follow the screen.
4. Go to **Settings**, **General**, **About**, **Certificate Trust Settings**, and switch **PiSCU-LAN** on. Without this the warning stays.

Does the iPhone refuse at step 3? Stolen Device Protection can be the reason; it must be off while you install, unless you are at a familiar place such as home.

### Android

![Android: Settings, Security and privacy, More security settings, Encryption and credentials, Install a certificate, CA certificate, Install anyway, and the file](images/certificate-android.svg)

1. Download the certificate, and do not open the file: Android installs it only from Settings.
2. Open **Settings**, **Security & privacy**, **More security settings**, **Encryption & credentials**. Another make of phone? Search in Settings for
   **CA certificate**.
3. Tap **Install a certificate**, **CA certificate**, **Install anyway**.
4. Choose `piscu-lan.crt`.

Android may say from then on that **the network may be monitored**. It says that about any certificate that you add. This one only works for your Pi.

### Mac

For Safari, Chrome and Edge.

![Mac: drag the file into the login keychain, double-click the certificate, open Trust, and choose Always Trust](images/certificate-mac.svg)

1. Open **Keychain Access**: press ⌘ Space and type its name. Choose **login**.
2. Drag `piscu-lan.crt` from your Downloads into the window.
3. Double-click **PiSCU-LAN** in the list.
4. Open **Trust**.
5. At **When using this certificate**, choose **Always Trust**. Close the window.

### Linux

For Chrome.

![Chrome on Linux: Installed by you, Trusted certificates, Import](images/certificate-linux.svg)

1. Open `chrome://certificate-manager/localcerts/usercerts`.
2. At **Trusted certificates**, choose **Import**.
3. Choose `piscu-lan.crt`.

### Firefox

**On Windows and Mac,** first do step 3 for Windows or the Mac. Firefox uses what you installed there, if this is on:

![Firefox: Settings, Privacy and Security, Certificates, and the switch to trust certificates that you installed](images/certificate-firefox.svg)

**On Linux,** open **Manage certificates** on that same page, then **Authorities**, **Import…** Choose `piscu-lan.crt` and switch on **Trust this CA to identify websites**.

---

## If it does not work

| What you see | What to do |
|---|---|
| Still **Not secure** | The certificate is probably in the wrong store. Do step 3 again with the same file, and mind 3.3 and 3.4. |
| Still **Not secure**, and the store is right | The browser may still be running in the background. Open `chrome://restart` (Edge: `edge://restart`). |
| You made a new certificate | The one that you installed no longer fits. Do steps 2 to 5 again. |
| Another computer or phone warns | Install the certificate there too: [step 3 on other devices](#step-3-on-other-devices). |
| An iPhone still warns | Switch it on under **Certificate Trust Settings**: point 4 of [iPhone and iPad](#iphone-and-ipad). |
| Firefox warns | See [Firefox](#firefox). |

In a Dutch Windows, Trusted Root Certification Authorities is called **Vertrouwde basiscertificeringsinstanties**.

To undo it, see [the guide](GUIDE.md#without-the-browsers-warning-and-as-an-app), which also tells what the certificate can and cannot do.
