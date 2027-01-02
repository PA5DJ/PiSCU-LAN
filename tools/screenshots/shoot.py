"""Makes the screenshots of the web interface in docs/images.

Starts serve.py (the web interface with a simulated radio and example data) and goes through the
wizard and every page in a headless browser, 1080 pixels wide, as http://piscu-lan.local.

Needs Playwright (pip install playwright) and Microsoft Edge or Chrome. From the repository root:

    python tools/screenshots/shoot.py                 # Edge
    python tools/screenshots/shoot.py --browser chrome
    python tools/screenshots/shoot.py --only rig      # only the pictures of rig control
    python tools/screenshots/shoot.py --only log      # only those of FT8, the logbook and the logs
    python tools/screenshots/shoot.py --only plugins
    python tools/screenshots/shoot.py --only certificate   # those of Windows in CERTIFICATE.md were made by hand
"""

import argparse
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "images"
HERE = Path(__file__).resolve().parent
HOSTNAME, PORT = "piscu-lan", 8090  # as in serve.py
ACCOUNT = ("operator", "a long password")  # as in serve.py
URL = f"http://{HOSTNAME}.local:{PORT}/"
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def wait_for_server(server: subprocess.Popen) -> None:
    for _ in range(100):
        if server.poll() is not None:
            break
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=1).read()
            return
        except OSError:
            time.sleep(0.1)
    raise SystemExit("the web interface did not start")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--browser", default="msedge", help="msedge or chrome")
    ap.add_argument("--only", choices=["pages", "rig", "log", "plugins", "certificate"],
                    help="only the pictures of the wizard and the pages, of rig control, of FT8 and the logbook, of the plugins, or of the certificate")
    args = ap.parse_args()
    if args.only in (None, "pages"):
        run(args.browser, shoot_all)
    if args.only in (None, "rig"):
        run(args.browser, shoot_rig, "FTDX10")
        run(args.browser, shoot_two_scopes, "FTDX101MP")
    if args.only in (None, "log"):
        run(args.browser, shoot_log, "FTDX10")
    if args.only in (None, "plugins"):
        run(args.browser, shoot_plugins, "FTDX10", "plugins")
    if args.only in (None, "certificate"):
        run(args.browser, shoot_certificate, "FTDX10")


def run(channel: str, shoot, *how: str) -> None:
    with tempfile.TemporaryDirectory() as work:
        server = subprocess.Popen([str(PYTHON), str(HERE / "serve.py"), work, *how], cwd=ROOT)
        try:
            wait_for_server(server)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    channel=channel,
                    args=[f"--host-resolver-rules=MAP {HOSTNAME}.local 127.0.0.1"],
                )
                page = browser.new_page(viewport={"width": 1080, "height": 600}, color_scheme="light", locale="en-GB")
                shoot(page)
                browser.close()
        finally:
            server.terminate()
            server.wait()


def shot(page, name: str, full: bool = True) -> None:
    page.mouse.move(0, 0)  # not over a tile
    page.wait_for_timeout(300)  # fonts and the last redraw
    page.screenshot(path=OUT / name, full_page=full)
    print("made", name)


def submit(page, step: int) -> None:
    page.locator(f'form[data-step="{step}"] footer button:not([data-back])').click()


def start_control(page, width: int, height: int, wait: int = 22000) -> None:
    """Log in on a server started with a model and take the radio, on a computer screen."""
    page.set_viewport_size({"width": width, "height": height})
    page.goto(URL)
    login = {"username": ACCOUNT[0], "password": ACCOUNT[1]}
    assert page.evaluate("""async (login) => (await fetch("/api/login", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(login)})).ok""", login)
    page.goto(URL + "#radio")
    page.reload()
    page.locator("#rc-start").click()
    page.get_by_role("button", name="Stop control").wait_for()
    page.locator("#rc-passband canvas").wait_for()
    page.wait_for_timeout(wait)  # the waterfall fills to the bottom


def shoot_certificate(page) -> None:
    """The steps of docs/CERTIFICATE.md. The example server has no HTTPS, so the answers about the certificate are made here."""
    one = {"names": [HOSTNAME, f"{HOSTNAME}.local", "192.168.1.50"], "made": 1798817626, "until": 1869665626,
           "sha1": "24:7C:BC:57:5D:17:5E:E0:45:A9:9B:A3:39:61:14:76:5E:87:32:80"}  # as in the pictures of Windows
    state = {"possible": True, "used": None, "new": None}

    def answer(route):
        do = (route.request.post_data_json or {}).get("do")
        if do:
            state.update({"new": one} if do == "make" else {"used": one, "new": None})
        route.fulfill(json=state)

    def picture(name, *marks):
        page.evaluate("""(marks) => { for (const e of document.querySelectorAll("button, a, summary"))
            e.style.boxShadow = marks.some((m) => e.matches(m)) ? "0 0 0 1px #fff, 0 0 0 4px #d02020" : ""; }""", marks)
        page.mouse.move(0, 0)
        page.wait_for_timeout(300)
        page.locator("#cert").screenshot(path=OUT / name)
        print("made", name)

    page.route("**/api/certificate", answer)
    page.route("**/piscu-lan.crt", lambda route: route.fulfill(body=b"example", content_type="application/x-x509-ca-cert"))
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(URL)
    login = {"username": ACCOUNT[0], "password": ACCOUNT[1]}
    assert page.evaluate("""async (login) => (await fetch("/api/login", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(login)})).ok""", login)
    page.goto(URL + "#certificate")
    page.reload()
    page.get_by_text("Start with step 1").wait_for()
    picture("certificate-make.png", "#cert-make")
    page.locator("#cert-make").click()
    page.get_by_text("go on with step 2").wait_for()
    picture("certificate-download.png", "#cert-file")
    page.locator("#cert-file").click()
    page.get_by_text("Downloaded: piscu-lan.crt").wait_for()
    page.locator("#cert-steps summary").first.click()
    picture("certificate-use.png", "#cert-use")
    page.locator("#cert-use").click()
    page.get_by_text("The Pi uses it now").wait_for()
    page.locator("#cert-steps summary").first.click()
    picture("certificate-used.png")
    # As after opening it again, when the browser offers the app.
    page.evaluate("""showCertificate(certNow); certGot = ""; showCertificate(certNow); document.getElementById("app-install").hidden = false""")
    picture("certificate-app.png", "#app-install")


def shoot_rig(page) -> None:
    start_control(page, 1280, 800)
    shot(page, "radio.png")

    # The question before the tuner transmits.
    page.locator("#rc .rc-key", has_text="TUNE").filter(has_not_text="TUNER").click()
    page.locator("#rc-warn").wait_for()
    page.evaluate("document.activeElement.blur()")
    shot(page, "radio-tune.png", full=False)


def shoot_log(page) -> None:
    """FT8 with a QSO going on, the logbook, its settings and the logs."""
    start_control(page, 1280, 800, wait=1000)
    page.locator("#log-fold").click()
    page.locator("#log-panel input[name=callsign]").fill("G0AAA")
    page.locator("#log-panel input[name=locator]").fill("IO91")
    page.locator("#log-before tr").first.wait_for()
    page.evaluate("document.activeElement.blur()")
    page.wait_for_timeout(300)
    page.locator("#log-panel").screenshot(path=OUT / "radio-log.png")
    print("made radio-log.png")

    page.goto(URL + "#digi")
    page.locator('#digi button[data-mode="FT8"]').click()
    page.select_option("#digi-band", "14074000")
    page.locator("#digi-usb").click()
    page.locator("#digi-rows tr", has_text="CQ K1ABC").first.dblclick(timeout=60000)  # this enables transmitting too
    page.locator("#digi-mine-rows tr", has_text="K1ABC -09").first.wait_for(timeout=60000)
    page.wait_for_timeout(8000)  # our report is on the air
    page.evaluate("document.activeElement.blur()")
    shot(page, "digi.png")
    page.set_viewport_size({"width": 1600, "height": 950})
    page.locator("#digi-names").check()
    page.locator("#digi-tall").click()
    page.wait_for_timeout(500)
    page.evaluate("scrollTo(0, 0)")
    shot(page, "digi-vertical.png", full=False)
    page.locator("#digi-tall").click()
    page.locator("#digi-tall").click()  # past the right, to horizontal
    page.locator("#digi-names").uncheck()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator("#digi-halt").click()

    page.goto(URL + "#logbook")
    page.locator("#log-rows tr", has_text="K9XYZ").wait_for()
    shot(page, "logbook.png")
    page.locator("#log-rows tr", has_text="G0AAA").click(button="right")
    page.locator("#log-context").wait_for()
    shot(page, "logbook-menu.png", full=False)
    page.keyboard.press("Escape")
    page.locator("#log-file").click()
    page.locator("#log-sql").click()
    page.locator("#log-sql-books", has_text="466 QSOs").wait_for()
    page.evaluate("document.activeElement.blur()")
    shot(page, "logbook-network.png", full=False)
    page.locator("#log-sql-cancel").click()
    page.locator("#log-export").click()
    page.evaluate("document.activeElement.blur()")
    shot(page, "logbook-export.png", full=False)
    page.locator("#log-export-cancel").click()

    page.set_viewport_size({"width": 1080, "height": 600})
    page.goto(URL + "#servers")
    page.locator("#servers-rows tr", has_text="Club").wait_for()
    shot(page, "logbook-settings.png")
    page.wait_for_timeout(6000)  # until the lines are written
    page.goto(URL + "#logs")
    page.locator("#logs-rows tr").first.wait_for()
    shot(page, "logs.png")


def shoot_plugins(page) -> None:
    """The list of plugins, the page of an antenna switch, and that of the rotator."""
    start_control(page, 1080, 800, wait=0)
    page.goto(URL + "#meister")
    page.locator("#meister .pl-state", has_text="Antenna OK").wait_for()
    page.locator('#meister button.on[data-port="1"]').wait_for()
    shot(page, "plugin-meister.png")
    page.locator("#meister .pl-tabs button", has_text="Settings").click()
    page.locator("#meister .pl-parts button", has_text="Antennas").click()
    page.locator("#meister .pl-masks").wait_for()
    shot(page, "plugin-antennas.png")
    page.goto(URL + "#rotator")
    page.locator("#rotator .rot-link.good").wait_for()
    page.wait_for_timeout(1500)  # the map
    page.locator("#rotator .rot-to input").first.fill("120")
    page.locator("#rotator .rot-to button").first.click()
    page.wait_for_timeout(2500)
    for _ in range(100):  # the propagation; "wait_for_function" is against the page's own rules
        if page.evaluate("plPages.rotator.prop.whole"):
            break
        page.wait_for_timeout(100)
    shot(page, "plugin-rotator.png")
    page.locator("#rotator .rot-view button", has_text="Full map").click()
    page.wait_for_timeout(1500)
    shot(page, "plugin-rotator-map.png")
    page.locator("#rotator .rot-view button", has_text="Compass").click()
    page.locator("#rotator .rot-stop").click()
    page.goto(URL + "#amplifier")
    page.locator("#amplifier .rot-link.good").wait_for()
    page.wait_for_timeout(600)
    shot(page, "plugin-amplifier.png")
    page.set_viewport_size({"width": 1500, "height": 900})
    page.goto(URL + "#radio")
    page.locator("#amp-fold").click()
    page.locator("#rc-amp .rot-link.good").wait_for()
    page.wait_for_timeout(900)
    shot(page, "radio-amplifier.png")
    page.locator("#amp-fold").click()
    page.set_viewport_size({"width": 1080, "height": 800})
    page.locator("#rc-start").evaluate("(key) => key.click()")  # leaving the radio's pages asks otherwise
    page.wait_for_timeout(1000)
    page.goto(URL + "#plugins")
    page.locator('.plugin-item[data-key="dashboard"] button').click()
    page.locator("#plugin-status-dashboard.good").wait_for()
    shot(page, "plugin-dashboard.png")
    page.locator('.plugin-item[data-key="meister"] button').click()
    page.locator("#plugin-status-meister.good").wait_for()
    shot(page, "plugins.png")


def shoot_two_scopes(page) -> None:
    start_control(page, 1400, 800)
    shot(page, "radio-ftdx101.png")


def shoot_all(page) -> None:
    # The example server has no HTTPS, and then the wizard has no step for the certificate.
    page.route("**/api/certificate", lambda route: route.fulfill(json={"possible": True, "used": None, "new": None}))
    page.goto(URL)
    page.locator("#code button").wait_for()
    shot(page, "start.png")

    page.locator("#code button").click()
    page.locator('form[data-step="0"]').wait_for()
    page.locator("#find-radio").click()
    page.get_by_text("Found: FTDX10").wait_for()
    shot(page, "wizard-radio.png")

    submit(page, 0)
    page.locator("#w-header svg").wait_for()
    shot(page, "wizard-scope.png")

    submit(page, 1)
    page.fill("#w-user", "operator")
    page.fill("#w-pass", "a long password")
    page.fill("#w-pass2", "a long password")
    page.evaluate("document.activeElement.blur()")  # no focus ring, no reveal button
    shot(page, "wizard-login.png")

    submit(page, 2)
    page.locator("#plugin-list .plugin-item").first.wait_for()
    shot(page, "wizard-plugins.png")

    page.locator("#plugins-next").click()
    page.locator("#network-next").wait_for(state="visible")
    page.get_by_text("Shack", exact=True).first.wait_for()
    shot(page, "wizard-network.png")

    page.locator("#network-next").click()
    page.get_by_text("Start with step 1").wait_for()
    shot(page, "wizard-certificate.png")

    page.locator("#w-cert-next").click()
    page.get_by_role("link", name="Show status").wait_for()
    shot(page, "wizard-finish.png")
    page.unroute("**/api/certificate")

    page.get_by_role("link", name="Show status").click()
    page.get_by_text("frames per second").wait_for()
    page.wait_for_timeout(4000)  # a steady frame rate
    shot(page, "status.png")

    page.goto(URL + "#home")
    page.locator("#home-radio", has_text="FTDX10").wait_for()
    shot(page, "home.png")

    page.goto(URL + "#settings")
    page.locator("#s-header svg").wait_for()
    shot(page, "settings.png")

    page.goto(URL + "#network")
    page.get_by_text("Club station").wait_for()
    page.get_by_text("SSH is off").wait_for()
    shot(page, "network.png")

    # After a change of address: the question to keep it, scrolled as far as a reader would be.
    page.request.post(f"http://127.0.0.1:{PORT}/api/example/confirm", data={"seconds": 174})
    page.evaluate("showConfirm(174, 'http://192.168.1.60/')")
    page.get_by_role("button", name="Keep the new settings").wait_for()
    page.evaluate("window.scrollTo(0, 264)")
    shot(page, "network-confirm.png", full=False)
    page.request.post(f"http://127.0.0.1:{PORT}/api/example/confirm", data={"seconds": 0})

    page.goto(URL + "#time")
    page.reload()  # without the question, which stays on every page until answered
    page.get_by_text("Last check").wait_for()
    shot(page, "time.png")

    page.goto(URL + "#bluetooth")
    page.reload()  # without the question, which stays on every page until answered
    page.get_by_text("Shack laptop wants to pair").wait_for()
    shot(page, "bluetooth.png")

    page.goto(URL + "#users")
    page.get_by_text("operator (you)").wait_for()
    shot(page, "users.png")

    page.goto(URL + "#update")
    page.get_by_text("Newest on GitHub").wait_for()
    shot(page, "update.png")


if __name__ == "__main__":
    main()
