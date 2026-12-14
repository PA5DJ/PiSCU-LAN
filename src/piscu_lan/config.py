"""Configuration file (TOML), see ``config/piscu-lan.example.toml``."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .protocol.constants import DEFAULT_CAPABILITIES, DEFAULT_PASSWORD, DEFAULT_USERNAME, PORT_RANGE
from .server.session import Account, SessionConfig
from .server.udp import ServerConfig

log = logging.getLogger(__name__)

SIMULATE = "simulate"


@dataclass(frozen=True, slots=True)
class RadioConfig:
    #: Serial device, pyserial URL, or "simulate".
    port: str = SIMULATE
    model: str = "FTDX10"
    baudrate: int = 38400
    rtscts: bool = False


@dataclass(frozen=True, slots=True)
class Config:
    server: ServerConfig
    radio: RadioConfig = field(default_factory=RadioConfig)


class ConfigError(ValueError):
    pass


def _get(table: dict, key: str, typ: type | tuple[type, ...], default):
    value = table.get(key, default)
    if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
        raise ConfigError(f"'{key}' must be {getattr(typ, '__name__', typ)}, got {value!r}")
    return value


def parse(data: dict) -> Config:
    net = data.get("network", {})
    radio = data.get("radio", {})
    cat = data.get("cat", {})
    sess = data.get("session", {})

    base_port = _get(net, "base_port", int, 50000)
    if base_port not in PORT_RANGE or base_port + 3 not in PORT_RANGE:
        log.warning("base_port %d is outside the range a real SCU-LAN10 allows", base_port)

    accounts = []
    for a in data.get("account", []):
        username = _get(a, "username", str, None)
        password = a.get("password")
        digest = a.get("password_sha256")
        if (password is None) == (digest is None):
            raise ConfigError(f"account {username!r}: give exactly one of password / password_sha256")
        accounts.append(Account(username, password, digest))
    if not accounts:
        log.warning("no [[account]] configured: using factory login %r", DEFAULT_USERNAME)
        accounts.append(Account(DEFAULT_USERNAME, DEFAULT_PASSWORD))

    caps_hex = _get(sess, "capabilities", str, DEFAULT_CAPABILITIES.hex())
    try:
        caps = bytes.fromhex(caps_hex)
    except ValueError:
        caps = b""
    if len(caps) != 5:
        raise ConfigError("session.capabilities must be 5 bytes of hex")

    session = SessionConfig(
        accounts=tuple(accounts),
        capabilities=caps,
        timeout=float(_get(sess, "timeout", (int, float), 5.0)),
        on_session_end=_get(cat, "on_session_end", str, "TX0;"),
    )
    polls = _get(cat, "poll_commands", list, ["RM1;"])
    if not all(isinstance(p, str) and p.endswith(";") for p in polls):
        raise ConfigError("cat.poll_commands must be CAT commands ending in ';'")
    server = ServerConfig(
        session=session,
        bind=_get(net, "bind", str, "0.0.0.0"),
        base_port=base_port,
        poll_commands=tuple(polls),
        poll_interval=float(_get(cat, "poll_interval", (int, float), 0.25)),
    )
    return Config(
        server=server,
        radio=RadioConfig(
            port=_get(radio, "port", str, SIMULATE),
            model=_get(radio, "model", str, "FTDX10"),
            baudrate=_get(radio, "baudrate", int, 38400),
            rtscts=_get(radio, "rtscts", bool, False),
        ),
    )


def load(path: str | Path | None) -> Config:
    if path is None:
        return parse({})
    with open(path, "rb") as f:
        return parse(tomllib.load(f))
