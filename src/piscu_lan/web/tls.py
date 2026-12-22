"""HTTPS for the web interface: a self-signed certificate of this Pi, made once with openssl.

The browser gives the microphone only to a page on https:// (or localhost). A self-signed
certificate makes the browser warn once; the fingerprint on the status page lets the user check
that the warning is about this Pi. The certificate names the hostname, hostname.local, localhost
and the IPv4 addresses the Pi had when it was made, and is valid for ten years.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import socket
import ssl
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

CERT = "web.crt"
KEY = "web.key"
DAYS = 3650


def addresses() -> list[str]:
    """This machine's IPv4 addresses, best effort: the one with the default route and those of its name."""
    found = ["127.0.0.1"]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # nothing is sent: only picks the outgoing address
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    return [a for i, a in enumerate(found) if a not in found[:i] and not a.startswith("0.")]


def ensure_certificate(directory: Path) -> tuple[Path, Path] | None:
    """The certificate and key in ``directory``, made now if missing. None if openssl is not there or fails."""
    crt, key = directory / CERT, directory / KEY
    if crt.is_file() and key.is_file():
        return crt, key
    openssl = shutil.which("openssl")
    if openssl is None:
        log.warning("no HTTPS: openssl is not installed (sudo apt install openssl)")
        return None
    host = socket.gethostname().split(".")[0] or "piscu-lan"
    names = [host, f"{host}.local", "localhost"]
    san = ",".join([f"DNS:{n}" for n in names] + [f"IP:{a}" for a in addresses()])
    new_crt, new_key = crt.with_suffix(".crt.new"), key.with_suffix(".key.new")
    argv = [
        openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
        "-days", str(DAYS), "-subj", f"/CN={host}", "-addext", f"subjectAltName={san}",
        "-keyout", str(new_key), "-out", str(new_crt),
    ]
    old_mask = os.umask(0o077)  # the key is for this program only
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("no HTTPS: openssl failed: %s", exc)
        return None
    finally:
        os.umask(old_mask)
    if done.returncode != 0 or not new_crt.is_file() or not new_key.is_file():
        log.warning("no HTTPS: openssl failed: %s", done.stderr.strip()[-300:])
        new_crt.unlink(missing_ok=True)
        new_key.unlink(missing_ok=True)
        return None
    os.replace(new_key, key)
    os.replace(new_crt, crt)
    log.info("made a certificate for HTTPS: %s", san)
    return crt, key


def context(crt: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(crt, key)
    return ctx


def fingerprint(crt: Path) -> str:
    """SHA-256 of the certificate, as browsers show it: AB:CD:..."""
    der = ssl.PEM_cert_to_DER_cert(crt.read_text())
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())
