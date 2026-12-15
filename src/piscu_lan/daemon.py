"""``piscu-lan``: run the SCU-LAN10 emulator.

    piscu-lan --simulate                     # no radio needed
    piscu-lan --config /etc/piscu-lan.toml
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import signal

from . import __version__
from .audio import AplayAudio, ArecordAudio, SimulatedAudio, WavFileAudio, WavFileSink
from .cat import SerialTransport, SimulatedRadio
from .config import SIMULATE, AudioConfig, Config, ConfigError, ScopeConfig, load
from .scope import FT4222Scope, SimulatedScope
from .server.udp import ScuLanServer

log = logging.getLogger("piscu_lan")


def make_audio(cfg: AudioConfig):
    if cfg.source == SIMULATE:
        return SimulatedAudio()
    if cfg.source == "wav":
        try:
            return WavFileAudio(cfg.wav)
        except (OSError, ValueError) as exc:
            raise ConfigError(f"audio.wav: {exc}") from exc
    if cfg.source == "alsa":
        return ArecordAudio(cfg.device)
    return None


def make_tx_audio(cfg: AudioConfig):
    if cfg.tx == "alsa":
        return AplayAudio(cfg.tx_device, cfg.tx_buffer_ms)
    if cfg.tx == "wav":
        return WavFileSink(cfg.tx_wav)
    return None


def make_scope(cfg: ScopeConfig):
    if cfg.source == SIMULATE:
        return SimulatedScope(fps=cfg.max_fps)
    if cfg.source == "esp32":
        from .scope.acc_serial import AccSerialScope

        return AccSerialScope(cfg.port, transform=cfg.transform, max_fps=cfg.max_fps)
    if cfg.source == "ft4222":
        from .scope.ft4222 import FT4222Device

        return FT4222Scope(
            lambda: FT4222Device(cfg.description, cfg.library or None),
            transform=cfg.transform,
            max_fps=cfg.max_fps,
        )
    return None


def simulate_all(cfg: Config) -> Config:
    return dataclasses.replace(
        cfg,
        radio=dataclasses.replace(cfg.radio, port=SIMULATE),
        audio=dataclasses.replace(cfg.audio, source=SIMULATE),
        scope=dataclasses.replace(cfg.scope, source=SIMULATE),
    )


async def run(args: argparse.Namespace) -> None:
    cfg = load(args.config)
    if args.simulate:
        cfg = simulate_all(cfg)
    if args.radio:
        cfg = dataclasses.replace(cfg, radio=dataclasses.replace(cfg.radio, port=args.radio))
    if args.base_port:
        cfg = dataclasses.replace(cfg, server=dataclasses.replace(cfg.server, base_port=args.base_port))

    if cfg.radio.port == SIMULATE:
        log.info("using a simulated %s", cfg.radio.model)
        radio = SimulatedRadio(cfg.radio.model)
    else:
        radio = SerialTransport(cfg.radio.port, cfg.radio.baudrate, rtscts=cfg.radio.rtscts)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass  # Windows: Ctrl+C raises KeyboardInterrupt instead

    audio = make_audio(cfg.audio)
    tx_audio = make_tx_audio(cfg.audio)
    scope = make_scope(cfg.scope)
    log.info("RX audio: %s, TX audio: %s, scope: %s", cfg.audio.source, cfg.audio.tx, cfg.scope.source)

    async with ScuLanServer(cfg.server, radio, audio=audio, scope=scope, tx_audio=tx_audio):
        await stop.wait()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="piscu-lan", description="Open SCU-LAN10 emulator")
    ap.add_argument("-c", "--config", help="TOML config file")
    ap.add_argument("--simulate", action="store_true", help="simulate radio, audio and scope")
    ap.add_argument("--radio", help="serial port of the radio's CAT (overrides config)")
    ap.add_argument("--base-port", type=int, help="first of the four UDP ports")
    ap.add_argument("-v", "--verbose", action="count", default=0)
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose > 1 else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run(args))
    except ConfigError as exc:
        log.error("config: %s", exc)
        return 2
    except OSError as exc:
        log.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
