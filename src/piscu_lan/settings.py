"""The settings the web interface can change, and writing the config file.

The file is read and written as plain TOML tables, so settings that the web
interface does not know stay as they are. Comments are not kept.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import tomllib
from pathlib import Path

from .config import AUTO, ConfigError, parse
from .protocol import Channel

MODELS = ("FTDX10", "FTDX101D", "FTDX101MP", "FT-710")
#: The radios go no faster than 38400 on USB.
BAUDRATES = (4800, 9600, 19200, 38400)
HEADER = "# PiSCU-LAN, written by its web interface.\n# All settings with explanation: config/piscu-lan.example.toml\n"
#: What the client can send: 33 bytes, zero-terminated.
MAX_LOGIN = 32
#: As the SCU-LAN10's own setting tool asks for.
MIN_USERNAME = 4
MIN_PASSWORD = 10
MAX_USERS = 10
#: The UDP port of each channel, as named in the file and in the web interface.
UDP_PORTS = {"base_port": Channel.CTRL, "cat_port": Channel.CAT, "audio_port": Channel.AUDIO, "scope_port": Channel.SCOPE}
#: What a reset brings back: the installer's deploy/piscu-lan.toml, without its [web] table.
DEFAULTS = {
    "radio": {"port": "auto", "model": "FTDX10", "baudrate": 38400},
    "audio": {"source": "alsa", "device": "auto", "tx": "alsa", "tx_device": "auto"},
    "scope": {"source": "acc"},
    "safety": {"max_tx_seconds": 180, "link_timeout": 2.5},
}


def reset(data: dict, code: str) -> dict:
    """The factory settings, with no users, so the wizard opens again, with ``code``.
    The web interface stays where it is, so the browser can still reach it."""
    web = {k: v for k, v in data.get("web", {}).items() if k in ("port", "https_port", "bind")}
    hotspot = {"hotspot": dict(data["hotspot"])} if "hotspot" in data else {}  # as the other network settings
    return {"web": web | {"setup_code": code}, **{name: dict(table) for name, table in DEFAULTS.items()}, **hotspot}


def load_raw(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def _value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    raise ConfigError(f"cannot write {type(v).__name__} to the config file")


def dump(data: dict) -> str:
    out = [HEADER]
    for name, table in data.items():
        tables = table if isinstance(table, list) else [table]
        head = f"[[{name}]]" if isinstance(table, list) else f"[{name}]"
        for t in tables:
            if not isinstance(t, dict):
                raise ConfigError(f"'{name}' must be a table")
            out.append("\n".join([head, *(f"{k} = {_value(v)}" for k, v in t.items())]) + "\n")
    return "\n".join(out)


def save(path: Path, data: dict) -> None:
    """Replaces the file in one go, so a power cut cannot leave half of it."""
    text = dump(data)
    parse(tomllib.loads(text))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name)  # mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def current(data: dict) -> dict:
    """The settings as the web interface shows them."""
    cfg = parse(data)
    accounts = data.get("account", [])
    return {
        "model": cfg.radio.model,
        "port": cfg.radio.port,
        "baudrate": cfg.radio.baudrate,
        "transmit": cfg.audio.tx != "off",
        "scope": cfg.scope.source != "off",
        **{key: cfg.server.ports[channel] for key, channel in UDP_PORTS.items()},
        "max_tx_seconds": cfg.server.session.ptt.max_tx,
        "bluetooth": cfg.bluetooth.enabled,
        "username": accounts[0]["username"] if accounts else "",
    }


def _need(ok: object, message: str) -> None:
    if not ok:
        raise ConfigError(message)


def _whole(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def check_username(name: object) -> str:
    _need(
        isinstance(name, str) and re.fullmatch(r"[!-~]{%d,%d}" % (MIN_USERNAME, MAX_LOGIN), name),
        f"the username must be {MIN_USERNAME} to {MAX_LOGIN} letters, digits or signs, without spaces",
    )
    return name


def password_hash(password: object) -> str:
    _need(
        isinstance(password, str) and re.fullmatch(r"[ -~]{%d,%d}" % (MIN_PASSWORD, MAX_LOGIN), password),
        f"the password must be {MIN_PASSWORD} to {MAX_LOGIN} characters, without accents",
    )
    return hashlib.sha256(password.encode()).hexdigest()


def usernames(data: dict) -> list[str]:
    return [a["username"] for a in data.get("account", [])]


def add_user(data: dict, name: object, password: object) -> dict:
    account = {"username": check_username(name), "password_sha256": password_hash(password)}
    _need(name not in usernames(data), f"the user {name} already exists")
    _need(len(usernames(data)) < MAX_USERS, f"there can be {MAX_USERS} users at most")
    return data | {"account": [*data.get("account", []), account]}


def change_password(data: dict, name: object, password: object) -> dict:
    _need(name in usernames(data), "this user does not exist")
    account = {"username": name, "password_sha256": password_hash(password)}
    return data | {"account": [account if a["username"] == name else a for a in data["account"]]}


def remove_user(data: dict, name: object) -> dict:
    _need(name in usernames(data), "this user does not exist")
    # The SCU-LAN10 goes back to its factory login then, which everybody knows.
    _need(len(usernames(data)) > 1, "the last user cannot be removed: add another one first")
    return data | {"account": [a for a in data["account"] if a["username"] != name]}


def update(data: dict, form: dict) -> dict:
    """``data`` with the web interface's ``form`` applied. Raises ConfigError."""
    new = {k: dict(v) if isinstance(v, dict) else v for k, v in data.items()}
    radio, audio, scope, net, safety = (new.setdefault(k, {}) for k in ("radio", "audio", "scope", "network", "safety"))

    if "model" in form:
        _need(form["model"] in MODELS, "choose a radio from the list")
        radio["model"] = form["model"]
    if "port" in form:
        port = form["port"]
        _need(isinstance(port, str) and re.fullmatch(r"auto|simulate|/dev/[\w./:+-]+", port), "invalid CAT port")
        radio["port"] = port
    if "baudrate" in form:
        _need(form["baudrate"] in BAUDRATES, "invalid baud rate")
        radio["baudrate"] = form["baudrate"]
    if "transmit" in form:
        audio["tx"] = "alsa" if form["transmit"] is True else "off"
    if "scope" in form or "model" in form:
        on = form.get("scope", scope.get("source") != "off")
        kind = "ft4222" if radio.get("model") == "FT-710" else "acc"
        scope["source"] = kind if on is True else "off"
    for gone in ("gpio", "pins"):  # from when a Pi 5 had a wiring of its own
        scope.pop(gone, None)
    for key in UDP_PORTS:
        if key in form:
            _need(_whole(form[key], 1024, 65535), "the UDP ports must be 1024 to 65535")
            net[key] = form[key]
    if "max_tx_seconds" in form:
        _need(_whole(form["max_tx_seconds"], 0, 3600), "the longest transmission must be 0 to 3600 seconds")
        safety["max_tx_seconds"] = form["max_tx_seconds"]
    if "bluetooth" in form:
        new["bluetooth"] = {"enabled": form["bluetooth"] is True}

    if "username" in form or form.get("password"):
        accounts = [dict(a) for a in new.get("account", [])] or [{}]
        name = form.get("username", accounts[0].get("username"))
        if name != accounts[0].get("username"):  # one from a hand-written file may be shorter
            _need(check_username(name) not in usernames(data), f"the user {name} already exists")
        accounts[0]["username"] = name
        password = form.get("password")
        if password:
            accounts[0].pop("password", None)
            accounts[0]["password_sha256"] = password_hash(password)
        _need("password" in accounts[0] or "password_sha256" in accounts[0], "choose a password")
        new["account"] = accounts

    # From the install template: "simulate" unless set. With a real radio, use its audio.
    audio.setdefault("source", "alsa")
    radio.setdefault("port", AUTO)
    parse(new)
    return new
