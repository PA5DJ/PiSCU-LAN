"""The logbooks on the internet that take a QSO: QRZ.com, HRDLog.net, eQSL.cc and Club Log.

For each of them two things that need no network: ``request`` makes what is sent, ``read`` says what an answer means.
Only ``fetch`` goes out: over HTTPS, with the certificate checked and without following a redirect, so a login never
goes to another address. No login is ever in an address, and what a service says is cleaned of it (``clean``).

The operator's data come under the names that ShackAssistant's Station Setup has for them. Club Log is the exception:
its interface for new programs wants a token, that the operator makes on Club Log's settings page, and not the
App Password that ShackAssistant uses.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .. import __version__
from .qrz import _NoRedirect

#: Seconds to wait for a service.
TIMEOUT = 15
AGENT = f"PiSCU-LAN/{__version__}"
NAMES = {"qrz": "QRZ.com", "hrdlog": "HRDLog.net", "eqsl": "eQSL.cc", "clublog": "Club Log"}
URLS = {
    "qrz": "https://logbook.qrz.com/api",
    "hrdlog": "https://robot.hrdlog.net/NewEntry.aspx",
    "eqsl": "https://www.eqsl.cc/qslcard/ImportADIF.cfm",
    "clublog": "https://clublog.org/api/v1/qso",
}
#: What switches a service on, in the station setup.
FLAGS = {"qrz": "QRZUpload", "hrdlog": "HrdLogUpload", "eqsl": "EqslUpload", "clublog": "ClubLogUpload"}
#: What each needs from the station setup; the first is the secret.
NEEDS = {
    "qrz": ("QRZAPI",),
    "hrdlog": ("HrdLogCode", "HrdLogCallsign"),
    "eqsl": ("EqslPassword", "EqslUser", "EqslQthNickname"),
    "clublog": ("ClubLogToken",),
}
MISSING = {"qrz": "API key", "hrdlog": "upload code", "eqsl": "password", "clublog": "token"}


@dataclass
class Answer:
    """``kind``: "added"; "duplicate", it was there already; "refused", this QSO is not good; "login", nothing will be
    accepted with these data; "later", try again, after ``wait`` seconds if it says so; "unknown"."""

    kind: str
    text: str = ""
    id: str = ""
    wait: float = 0


# ------------------------------------------------------------- a request


def record(qso: dict[str, str]) -> dict[str, str]:
    """The QSO as every service gets it. No end: ShackAssistant would take it for the time, and the same QSO would be
    in a logbook twice. No locator of ours: eQSL refuses one that differs from the profile."""
    date, _, clock = qso["start"].partition(" ")
    fields = {
        "STATION_CALLSIGN": qso["station"], "CALL": qso["callsign"], "QSO_DATE": date.replace("-", ""), "TIME_ON": clock.replace(":", ""),
        "BAND": qso["band"], "FREQ": f"{int(qso['freq']) / 1e6:.6f}" if qso["freq"] else "", "MODE": qso["mode"], "SUBMODE": qso["submode"],
        "RST_SENT": qso["sent"], "RST_RCVD": qso["received"], "GRIDSQUARE": qso["locator"],
    }  # fmt: skip
    return {tag: value.encode("ascii", "replace").decode() for tag, value in fields.items() if value}


def adif(fields: dict[str, str]) -> str:
    return "".join(f"<{tag}:{len(value)}>{value}" for tag, value in fields.items()) + "<EOR>"


def request(service: str, fields: dict[str, str], setup: dict[str, str]) -> tuple[str, bytes, dict[str, str]]:
    """The address, what is posted there and its headers, for a ``record``."""
    headers = {"User-Agent": AGENT, "Content-Type": "application/x-www-form-urlencoded"}
    secret, station = setup[NEEDS[service][0]], fields["STATION_CALLSIGN"]
    if service == "qrz":
        body = urllib.parse.urlencode({"KEY": secret, "ACTION": "INSERT", "ADIF": adif(fields)}).encode()
    elif service == "hrdlog":
        body = urllib.parse.urlencode({"Callsign": setup.get("HrdLogCallsign") or station, "Code": secret, "App": "PiSCU-LAN",
                                       "ADIFData": adif(fields)}).encode()  # fmt: skip
    elif service == "eqsl":
        used = {tag: fields[tag] for tag in ("CALL", "QSO_DATE", "TIME_ON", "BAND", "FREQ", "MODE", "SUBMODE", "RST_SENT") if tag in fields}
        used["TIME_ON"] = used["TIME_ON"][:4]
        if nickname := setup.get("EqslQthNickname"):
            used["APP_EQSL_QTH_NICKNAME"] = nickname
        file = f"PiSCU-LAN\n<PROGRAMID:9>PiSCU-LAN<EOH>\n{adif(used)}\n"
        # As a file in a form, as eQSL's own page sends it: its other way has the password in the address.
        edge = "----" + secrets.token_hex(16)
        parts = [("EQSL_USER", "", setup.get("EqslUser") or station), ("EQSL_PSWD", "", secret), ("Filename", '; filename="piscu-lan.adi"', file)]
        body = "".join(f'--{edge}\r\nContent-Disposition: form-data; name="{name}"{more}\r\n\r\n{value}\r\n' for name, more, value in parts).encode()
        body += f"--{edge}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={edge}"
    else:
        names = {"FREQ": "freq", "SUBMODE": "submode", "RST_SENT": "rst_sent", "RST_RCVD": "rst_rcvd", "GRIDSQUARE": "grid"}
        date, clock = fields["QSO_DATE"], fields["TIME_ON"]
        at = f"{date[:4]}-{date[4:6]}-{date[6:]}T{clock[:2]}:{clock[2:4]}:{clock[4:]}Z"
        qso = {"call": station, "dxcall": fields["CALL"], "datetime": at, "band": fields.get("BAND", ""), "mode": fields["MODE"]}
        body = json.dumps(qso | {name: fields[tag] for tag, name in names.items() if tag in fields}).encode()
        headers |= {"Content-Type": "application/json", "Authorization": f"Bearer {secret}"}
    return URLS[service], body, headers


def fetch(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, str, str]:
    """The status, what Retry-After says and the answer. Raises OSError when there is none."""
    try:
        with urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(url, body, headers), timeout=TIMEOUT) as r:
            return r.status, r.headers.get("Retry-After", ""), r.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers.get("Retry-After", ""), exc.read(200_000).decode("utf-8", "replace")


# -------------------------------------------------------------- an answer


def clean(text: str, setup: dict[str, str]) -> str:
    """One short line, without the data that log in, however they are written."""
    quote, forms = urllib.parse.quote, set()
    for first, *_ in NEEDS.values():
        if secret := setup.get(first, ""):
            forms |= {secret, " ".join(secret.split()), quote(secret), quote(secret, safe=""), urllib.parse.quote_plus(secret), html.escape(secret), html.escape(secret, False)}
    for change in (lambda t: t, lambda t: " ".join(html.unescape(re.sub(r"<[^>]*>", " ", t)).split())):  # before the tags go, and after
        text = change(text)
        for form in sorted(forms - {""}, key=len, reverse=True):
            text = re.sub(re.escape(form), "***", text, flags=re.I)
    return text if len(text) <= 200 else text[:200] + "…"


def read(service: str, status: int, after: str, text: str) -> Answer:
    if status == 429 or status >= 500:
        wait = float(after) if after.isascii() and after.isdigit() else 0
        return Answer("later", "asks to wait a while" if status == 429 else f"has a problem (HTTP {status})", wait=min(wait, 86400))
    if service == "clublog":
        return _clublog(status, text)
    if status in (401, 403):
        return Answer("login", f"does not let the Pi in (HTTP {status})")
    if status != 200:
        return Answer("unknown", f"gave an unexpected answer (HTTP {status})")
    return {"qrz": _qrz, "hrdlog": _hrdlog, "eqsl": _eqsl}[service](text)


def _qrz(text: str) -> Answer:
    result = re.search(r"\bRESULT=(\w+)", text, re.I)
    number = re.search(r"\bLOGIDS?=(\d+)", text, re.I)
    reason = re.search(r"\bREASON=([^&\r\n]*)", text, re.I)
    why = urllib.parse.unquote_plus(reason[1]).strip() if reason else ""
    kind = result[1].upper() if result else ""
    if kind in ("OK", "REPLACE"):
        return Answer("added", id=number[1] if number else "")
    if kind == "AUTH" or (kind == "FAIL" and re.search(r"api key|access key|subscription|not authori[sz]ed", why, re.I)):
        return Answer("login", f"does not accept the API key: {why or 'check it, and whether you have a subscription'}")
    if kind == "FAIL":
        return Answer("duplicate") if "duplicate" in why.lower() else Answer("refused", why or "refused, without a reason")
    return Answer("unknown", f"gave an unexpected answer: {text[:300]}")


def _hrdlog(text: str) -> Answer:
    if error := re.search(r"<error>(.*?)</error>", text, re.I | re.S):
        why = error[1].strip()
        if re.search("unknown user|invalid token", why, re.I):
            return Answer("login", f"does not accept the callsign and upload code ({why})")
        return Answer("refused", why or "refused, without a reason")
    if done := re.search(r"<insert>\s*(\d+)\s*</insert>", text, re.I):
        number = re.search(r"<id>\s*(\w+)\s*</id>", text, re.I)
        return Answer("added", id=number[1] if number else "") if int(done[1]) else Answer("duplicate")
    return Answer("unknown", f"gave an unexpected answer: {text[:300]}")


def _eqsl(text: str) -> Answer:
    def line(start: str) -> str:
        found = re.search(start + r"[^<\r\n]*", text, re.I)
        return found[0].strip() if found else ""

    if re.search(r"No match on eQSL_User/eQSL_Pswd|No such Username/Password", text, re.I):
        return Answer("login", "does not accept the callsign and password")
    if re.search("No match on APP_EQSL_QTH_NICKNAME", text, re.I):
        return Answer("login", "does not know the QTH nickname; capitals count")
    if re.search(r"Result:\s*[1-9]\d* out of", text, re.I):
        return Answer("added")
    if re.search("Duplicate", text, re.I):
        return Answer("duplicate")
    error = line("Error:")
    if re.search(r"\bdown\b", error, re.I):
        return Answer("later", "is down for maintenance")
    if why := error or line("Bad record:") or line("Warning:") or line("Result:"):
        return Answer("refused", why)
    return Answer("unknown", f"gave an unexpected answer: {text[:300]}")


def _clublog(status: int, text: str) -> Answer:
    try:
        data = json.loads(text)
    except ValueError:
        data = {}

    found: dict[str, object] = {}
    places = [data]
    while places:  # its manual names the fields, but not how deep they are
        place = places.pop(0)
        for name, value in place.items() if isinstance(place, dict) else []:
            if isinstance(value, dict):
                places.append(value)
            else:
                found.setdefault(name, value)
    said, state, number = str(found.get("message") or ""), str(found.get("status") or "").lower(), str(found.get("qsoid") or "")
    if status in (200, 201):
        if "qsoid" in found and state == "created" and not number:
            return Answer("login", "keeps nothing with this token: it was made in test mode")
        if state in ("created", "updated"):
            return Answer("added", str(found.get("warning") or ""), number)
        if state == "duplicate":
            return Answer("duplicate", id=number)
    if status == 401:
        return Answer("login", f"does not accept the token. {said}".strip())
    if status == 403:
        return Answer("login", said or "this callsign does not belong to the account of the token")
    if status in (400, 422):
        return Answer("refused", said or "refused, without a reason")
    return Answer("unknown", f"gave an unexpected answer (HTTP {status}): {said or text[:300]}")
