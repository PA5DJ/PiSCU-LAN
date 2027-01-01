# No browser warning, and PiSCU-LAN as an app

The Pi makes its HTTPS certificate itself, so the browser warns about the page. This guide takes that warning away on a Windows computer,
with Chrome or Edge. They can then also install PiSCU-LAN as an app. It takes about five minutes, and you only need it if you want this:
without it everything keeps working.

Do the steps in this order, on the computer where you want it. The red frames show where to click.

## 1. Make the certificate

Open PiSCU-LAN, go to **Configuration**, **Network** and scroll to **Without the browser's warning, and as an app**.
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

## If it does not work

| What you see | What to do |
|---|---|
| Still **Not secure** | The certificate is probably in the wrong store. Do step 3 again with the same file, and mind 3.3 and 3.4. |
| Still **Not secure**, and the store is right | The browser may still be running in the background. Open `chrome://restart` (Edge: `edge://restart`). |
| You made a new certificate | The one that you installed no longer fits. Do steps 2 to 5 again. |
| Another computer or phone warns | Install the certificate there too. The page has short instructions for Mac, iPhone, iPad and Android; those have not been tried yet. |
| Firefox warns | Firefox has a list of certificates of its own. |

In a Dutch Windows, Trusted Root Certification Authorities is called **Vertrouwde basiscertificeringsinstanties**.

To undo it, see [the guide](GUIDE.md#without-the-browsers-warning-and-as-an-app), which also tells what the certificate can and cannot do.
