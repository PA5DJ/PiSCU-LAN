"""Configuration file (TOML), see ``config/piscu-lan.example.toml``."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .detect import AUTO
from .protocol.constants import DEFAULT_CAPABILITIES, DEFAULT_PASSWORD, DEFAULT_USERNAME, PORT_RANGE
from .server.ptt import PttConfig
from .server.session import Account, SessionConfig
from .server.udp import ServerConfig

log = logging.getLogger(__name__)

SIMULATE = "simulate"


@dataclass(frozen=True, slots=True)
class RadioConfig:
    #: Serial device, pyserial URL, "auto" (the radio's CAT port) or "simulate".
    port: str = SIMULATE
    model: str = "FTDX10"
    baudrate: int = 38400
    rtscts: bool = False


DEFAULT_AUDIO_DEVICE = AUTO  # the only USB sound card
AUDIO_SOURCES = (SIMULATE, "alsa", "wav", "off")
TX_AUDIO_SINKS = ("alsa", "wav", "off")
SCOPE_SOURCES = (SIMULATE, "acc", "ft4222", "off")
SCOPE_TRANSFORMS = ("passthrough", "invert")
#: For source = "acc": PIO (Raspberry Pi 5) or the audio port (Pi 3, 4, Zero 2 W); auto = as this Pi.
SCOPE_METHODS = (AUTO, "pio", "pcm")


@dataclass(frozen=True, slots=True)
class AudioConfig:
    source: str = SIMULATE
    #: ALSA capture device of the radio's USB codec (see ``arecord -L``).
    device: str = DEFAULT_AUDIO_DEVICE
    #: For source = "wav": a 16 kHz 16-bit file, played in a loop.
    wav: str = ""
    #: Where the client's TX audio goes. Unless set, "alsa" if source is.
    tx: str = "off"
    #: ALSA playback device of the radio's USB codec (see ``aplay -L``).
    tx_device: str = DEFAULT_AUDIO_DEVICE
    #: Jitter buffer for TX audio.
    tx_buffer_ms: int = 200
    #: For tx = "wav": file to record to.
    tx_wav: str = ""


@dataclass(frozen=True, slots=True)
class ScopeConfig:
    source: str = SIMULATE
    #: For source = "acc": how to read it, see SCOPE_METHODS.
    method: str = AUTO
    description: str = "FT4222 A"
    library: str = ""
    max_fps: float = 25.0
    transform: str = "passthrough"


@dataclass(frozen=True, slots=True)
class WebConfig:
    #: TCP port of the web interface; 0 = off.
    port: int = 0
    #: HTTPS with a self-signed certificate of this Pi (made with openssl); 0 = off. Then ``port``
    #: sends browsers here, except those on the Pi itself (an SSH tunnel to localhost).
    https_port: int = 0
    bind: str = "0.0.0.0"
    #: Asked by the installation wizard, until there is an account.
    setup_code: str = ""
    #: The wizard needs no code this many minutes after the Pi started (SD card image).
    setup_minutes: int = 0


@dataclass(frozen=True, slots=True)
class BluetoothConfig:
    #: Offer the CAT port as a Bluetooth serial port (SPP).
    enabled: bool = False


@dataclass(frozen=True, slots=True)
class HotspotConfig:
    #: Make a Wi-Fi network of the Pi's own when it has no other network (hotspot.py).
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class HatConfig:
    """The PiSCU-LAN HAT (v1.2): status LEDs and the fan on the break-off part."""

    #: Status LEDs: SCOPE on GPIO 22, LAN/WIFI on GPIO 27, BT on GPIO 17.
    leds: bool = True
    #: 4-wire fan: PWM on GPIO 13 (inverted on the HAT), tacho on GPIO 6.
    fan: bool = True
    #: The fan starts at this CPU temperature (degrees C) and stops 3 degrees lower.
    fan_start: float = 55.0
    #: Full speed from this temperature on.
    fan_full: float = 70.0
    #: Speed at fan_start, 0 to 1.
    fan_min: float = 0.3


@dataclass(frozen=True, slots=True)
class Config:
    server: ServerConfig
    radio: RadioConfig = field(default_factory=RadioConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    scope: ScopeConfig = field(default_factory=ScopeConfig)
    web: WebConfig = field(default_factory=WebConfig)
    bluetooth: BluetoothConfig = field(default_factory=BluetoothConfig)
    hotspot: HotspotConfig = field(default_factory=HotspotConfig)
    hat: HatConfig = field(default_factory=HatConfig)


class ConfigError(ValueError):
    pass


def _get(table: dict, key: str, typ: type | tuple[type, ...], default):
    value = table.get(key, default)
    if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
        raise ConfigError(f"'{key}' must be {getattr(typ, '__name__', typ)}, got {value!r}")
    return value


def _choice(table: dict, key: str, choices: tuple[str, ...], default: str) -> str:
    value = _get(table, key, str, default)
    if value not in choices:
        raise ConfigError(f"'{key}' must be one of {', '.join(choices)}; got {value!r}")
    return value


def parse(data: dict) -> Config:
    net = data.get("network", {})
    radio = data.get("radio", {})
    cat = data.get("cat", {})
    sess = data.get("session", {})
    safety = data.get("safety", {})
    aud = data.get("audio", {})
    sco = data.get("scope", {})
    web = data.get("web", {})

    base_port = _get(net, "base_port", int, 50000)

    accounts = []
    for a in data.get("account", []):
        username = _get(a, "username", str, None)
        password = a.get("password")
        digest = a.get("password_sha256")
        if (password is None) == (digest is None):
            raise ConfigError(f"account {username!r}: give exactly one of password / password_sha256")
        accounts.append(Account(username, password, digest))
    web_port = _get(web, "port", int, 0)
    if not 0 <= web_port <= 65535:
        raise ConfigError("web.port must be 0 (off) to 65535")
    https_port = _get(web, "https_port", int, 0)
    if not 0 <= https_port <= 65535 or (https_port and https_port == web_port):
        raise ConfigError("web.https_port must be 0 (off) to 65535, and not web.port")
    if https_port and not web_port:
        raise ConfigError("web.https_port needs web.port: that is where browsers start")
    if not accounts:
        # With the web interface nothing runs until it has made an account.
        if not web_port:
            log.warning("no [[account]] configured: using factory login %r", DEFAULT_USERNAME)
        accounts.append(Account(DEFAULT_USERNAME, DEFAULT_PASSWORD))

    caps_hex = _get(sess, "capabilities", str, DEFAULT_CAPABILITIES.hex())
    try:
        caps = bytes.fromhex(caps_hex)
    except ValueError:
        caps = b""
    if len(caps) != 5:
        raise ConfigError("session.capabilities must be 5 bytes of hex")

    ptt = PttConfig(
        max_tx=float(_get(safety, "max_tx_seconds", (int, float), 180.0)),
        link_timeout=float(_get(safety, "link_timeout", (int, float), 2.5)),
    )
    if ptt.max_tx < 0 or ptt.link_timeout < 0:
        raise ConfigError("safety: times must be 0 (off) or more")

    session = SessionConfig(
        accounts=tuple(accounts),
        capabilities=caps,
        timeout=float(_get(sess, "timeout", (int, float), 5.0)),
        on_session_end=_get(cat, "on_session_end", str, "TX0;"),
        ptt=ptt,
    )
    polls = _get(cat, "poll_commands", list, ["RM0;"])
    if not all(isinstance(p, str) and p.endswith(";") for p in polls):
        raise ConfigError("cat.poll_commands must be CAT commands ending in ';'")
    server = ServerConfig(
        session=session,
        bind=_get(net, "bind", str, "0.0.0.0"),
        base_port=base_port,
        cat_port=_get(net, "cat_port", int, 0),
        audio_port=_get(net, "audio_port", int, 0),
        scope_port=_get(net, "scope_port", int, 0),
        poll_commands=tuple(polls),
        poll_interval=float(_get(cat, "poll_interval", (int, float), 0.1)),
    )
    ports = list(server.ports.values())
    if not all(1 <= p <= 65535 for p in ports):
        raise ConfigError("the UDP ports must be 1 to 65535")
    if len(set(ports)) < len(ports):
        raise ConfigError("control, CAT, audio and scope each need their own UDP port")
    if any(p not in PORT_RANGE for p in ports):
        log.warning("UDP ports %s: a real SCU-LAN10 only allows 49990 to 50009", ", ".join(map(str, ports)))
    return Config(
        server=server,
        radio=RadioConfig(
            port=_get(radio, "port", str, SIMULATE),
            model=_get(radio, "model", str, "FTDX10"),
            baudrate=_get(radio, "baudrate", int, 38400),
            rtscts=_get(radio, "rtscts", bool, False),
        ),
        audio=_parse_audio(aud),
        scope=ScopeConfig(
            source=_choice(sco, "source", SCOPE_SOURCES, SIMULATE),
            method=_choice(sco, "method", SCOPE_METHODS, AUTO),
            description=_get(sco, "description", str, "FT4222 A"),
            library=_get(sco, "library", str, ""),
            max_fps=float(_get(sco, "max_fps", (int, float), 25.0)),
            transform=_choice(sco, "transform", SCOPE_TRANSFORMS, "passthrough"),
        ),
        web=WebConfig(
            port=web_port,
            https_port=https_port,
            bind=_get(web, "bind", str, "0.0.0.0"),
            setup_code=_get(web, "setup_code", str, ""),
            setup_minutes=_get(web, "setup_minutes", int, 0),
        ),
        bluetooth=BluetoothConfig(enabled=_get(data.get("bluetooth", {}), "enabled", bool, False)),
        hotspot=HotspotConfig(enabled=_get(data.get("hotspot", {}), "enabled", bool, True)),
        hat=_parse_hat(data.get("hat", {})),
    )


def _parse_hat(hat: dict) -> HatConfig:
    cfg = HatConfig(
        leds=_get(hat, "leds", bool, True),
        fan=_get(hat, "fan", bool, True),
        fan_start=float(_get(hat, "fan_start", (int, float), 55.0)),
        fan_full=float(_get(hat, "fan_full", (int, float), 70.0)),
        fan_min=float(_get(hat, "fan_min", (int, float), 0.3)),
    )
    if not cfg.fan_start < cfg.fan_full:
        raise ConfigError("hat.fan_start must be lower than hat.fan_full")
    if not 0 <= cfg.fan_min <= 1:
        raise ConfigError("hat.fan_min must be 0 to 1")
    return cfg


def _parse_audio(aud: dict) -> AudioConfig:
    source = _choice(aud, "source", AUDIO_SOURCES, SIMULATE)
    cfg = AudioConfig(
        source=source,
        device=_get(aud, "device", str, DEFAULT_AUDIO_DEVICE),
        wav=_get(aud, "wav", str, ""),
        tx=_choice(aud, "tx", TX_AUDIO_SINKS, "alsa" if source == "alsa" else "off"),
        tx_device=_get(aud, "tx_device", str, DEFAULT_AUDIO_DEVICE),
        tx_buffer_ms=_get(aud, "tx_buffer_ms", int, 200),
        tx_wav=_get(aud, "tx_wav", str, ""),
    )
    if cfg.tx == "wav" and not cfg.tx_wav:
        raise ConfigError("audio.tx = 'wav' needs audio.tx_wav = '<file>'")
    if not 20 <= cfg.tx_buffer_ms <= 1000:
        raise ConfigError("audio.tx_buffer_ms must be between 20 and 1000")
    if cfg.source == "wav" and not cfg.wav:
        raise ConfigError("audio.source = 'wav' needs audio.wav = '<file>'")
    return cfg


def load(path: str | Path | None) -> Config:
    if path is None:
        return parse({})
    with open(path, "rb") as f:
        return parse(tomllib.load(f))
