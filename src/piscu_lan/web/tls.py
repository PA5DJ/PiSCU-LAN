"""HTTPS for the web interface: a self-signed certificate of this Pi, made once with openssl.

The browser gives the microphone only to a page on https:// (or localhost). A self-signed
certificate makes the browser warn once; the fingerprint on the status page lets the user check
that the warning is about this Pi. The certificate names the hostname, hostname.local, localhost
and the IPv4 addresses the Pi had when it was made, and is valid for ten years.

Who wants no warning, or the page as an app, can have another one (``make_trusted``): signed by an authority
to install on the computer or phone, that can only speak for this Pi and whose key nobody has.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

CERT = "web.crt"
KEY = "web.key"
DAYS = 3650
#: The certificate to trust: the one in use, and a new one that is not in use yet. Key, certificate and authority are
#: in one file, so it is there or it is not.
TRUSTED = "trusted.pem"
TRUSTED_NEW = "trusted-new.pem"
TRUSTED_DAYS = 820  # Apple takes no more than 825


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


@dataclass(frozen=True, slots=True)
class Trusted:
    """What is in a file of ``make_trusted``."""

    names: list[str]
    until: int  # Unix time
    authority: bytes  # DER, to install on a computer or phone

    def about(self) -> dict:
        prints = {name: ":".join(f"{b:02X}" for b in hashlib.new(name, self.authority).digest()) for name in ("sha1", "sha256")}
        return {"names": self.names, "made": self.until - TRUSTED_DAYS * 86400, "until": self.until} | prints


def read_trusted(path: Path) -> Trusted | None:
    """None if it is not there or not good."""
    try:
        text = path.read_text("ascii")
        names, until = re.match(r"Names: (.+)\nUntil: (\d+)\n", text).groups()
        authority = ssl.PEM_cert_to_DER_cert(_certificates(text)[1])
    except (OSError, ValueError, AttributeError, IndexError):
        return None
    return Trusted(names.split(), int(until), authority)


def _certificates(text: str) -> list[str]:
    return re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----\n", text, re.S)


def make_trusted(directory: Path) -> Trusted:
    """Makes TRUSTED_NEW. Raises OSError with a reason."""
    openssl = shutil.which("openssl")
    if openssl is None:
        raise OSError("openssl is not installed on the Pi")
    host = socket.gethostname().split(".")[0].lower()
    if not re.fullmatch(r"[a-z0-9-]{1,63}", host) or host == "localhost":
        raise OSError("the name of this Pi cannot be used in a certificate")
    ips = [a for a in addresses() if ipaddress.ip_address(a).is_private and not ipaddress.ip_address(a).is_loopback]
    names = [host, f"{host}.local"]
    allowed = [f"DNS:{n}" for n in names] + [f"IP:{a}" for a in ips]
    only = ",".join(f"permitted;{a}{'/255.255.255.255' if a.startswith('IP:') else ''}" for a in allowed)
    if not ips:  # a kind of name that is not mentioned would be allowed
        only += ",excluded;IP:0.0.0.0/0.0.0.0"
    # The key of the authority is locked with a password that is not written anywhere, and removed after the one
    # signature: whoever gets into the Pi or its SD card cannot make another certificate with it.
    env = os.environ | {"PISCU_PASS": secrets.token_hex(32)}
    with tempfile.TemporaryDirectory() as work:  # only this user can read it
        conf = Path(work, "conf")
        conf.write_text(
            "[req]\ndistinguished_name = dn\nprompt = no\n[dn]\n"
            f"CN = PiSCU-LAN {host}\n"
            "[ca]\nbasicConstraints = critical,CA:TRUE,pathlen:0\nkeyUsage = critical,keyCertSign\nsubjectKeyIdentifier = hash\n"
            f"nameConstraints = critical,{only}\n"
            "[pi]\nbasicConstraints = critical,CA:FALSE\nkeyUsage = critical,digitalSignature\nextendedKeyUsage = serverAuth\n"
            f"subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\nsubjectAltName = {','.join(allowed)}\n"
        )
        until = int(time.time()) + TRUSTED_DAYS * 86400
        make = [openssl, "req", "-x509", "-config", "conf", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-days", str(TRUSTED_DAYS)]
        for more in (
            ["-extensions", "ca", "-passout", "env:PISCU_PASS", "-keyout", "ca.key", "-out", "ca.crt"],
            ["-extensions", "pi", "-subj", f"/CN={host}.local", "-CA", "ca.crt", "-CAkey", "ca.key", "-passin", "env:PISCU_PASS", "-nodes", "-keyout", "pi.key", "-out", "pi.crt"],
        ):
            try:
                done = subprocess.run(make + more, cwd=work, env=env, capture_output=True, text=True, timeout=60, check=False)
            except subprocess.TimeoutExpired:
                raise OSError("openssl took too long") from None
            if done.returncode != 0:
                log.warning("openssl failed: %s", done.stderr.strip()[-300:])
                raise OSError("openssl could not make the certificate")
        text = f"Names: {' '.join(names + ips)}\nUntil: {until}\n" + "".join(Path(work, f).read_text() for f in ("pi.key", "pi.crt", "ca.crt"))
    part = directory / (TRUSTED_NEW + ".part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii", newline="\n") as f:
        f.write(text)
    context(part)  # raises ssl.SSLError, an OSError, if it cannot be used
    os.replace(part, directory / TRUSTED_NEW)
    log.info("made a certificate to trust, for %s", ", ".join(names + ips))
    return read_trusted(directory / TRUSTED_NEW)


def choose(directory: Path) -> tuple[Path, Path] | None:
    """The certificate and key to use: the trusted one if there is a good one, else the ordinary one."""
    path = directory / TRUSTED
    if path.is_file():
        try:
            context(path)
            return path, path
        except OSError as exc:
            log.warning("the certificate to trust cannot be used: %s", exc)
    return ensure_certificate(directory)


def context(crt: Path, key: Path | None = None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(crt, key)
    return ctx


def fingerprint(crt: Path) -> str:
    """SHA-256 of the certificate, as browsers show it: AB:CD:..."""
    der = ssl.PEM_cert_to_DER_cert(_certificates(crt.read_text())[0])
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())
