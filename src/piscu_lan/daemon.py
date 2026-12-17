"""``piscu-lan``: run the SCU-LAN10 emulator.

    piscu-lan --simulate                     # no radio needed
    piscu-lan --config /etc/piscu-lan/piscu-lan.toml
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import signal
import sys
from pathlib import Path

from . import __version__, detect, watchdog
from .audio import AplayAudio, ArecordAudio, SimulatedAudio, WavFileAudio, WavFileSink
from .bluetooth import BluetoothSerial
from .cat import SerialTransport, SimulatedRadio
from .config import SIMULATE, AudioConfig, Config, ConfigError, ScopeConfig, load
from .panel import Panel
from .quietlog import NoRepeats
from .scope import AccPcmScope, AccPioScope, FT4222Scope, SimulatedScope
from .server.udp import ScuLanServer
from .web.app import WebApp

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
    if cfg.source == "acc":
        method = detect.acc_method(cfg.method)
        if method == detect.PCM:
            log.info("scope from the ACC socket through the audio port (PCM), pins 12 and 38")
            return AccPcmScope(transform=cfg.transform, max_fps=cfg.max_fps)
        log.info("scope from the ACC socket through the PIO, pins 12 and 38")
        return AccPioScope(transform=cfg.transform, max_fps=cfg.max_fps)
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


def make_server(cfg: Config) -> ScuLanServer:
    if cfg.radio.port == SIMULATE:
        log.info("using a simulated %s", cfg.radio.model)
        radio = SimulatedRadio(cfg.radio.model)
    else:
        radio = SerialTransport(cfg.radio.port, cfg.radio.baudrate, rtscts=cfg.radio.rtscts)
    log.info("RX audio: %s, TX audio: %s, scope: %s", cfg.audio.source, cfg.audio.tx, cfg.scope.source)
    return ScuLanServer(
        cfg.server,
        radio,
        audio=make_audio(cfg.audio),
        scope=make_scope(cfg.scope),
        tx_audio=make_tx_audio(cfg.audio),
        bluetooth=BluetoothSerial() if cfg.bluetooth.enabled else None,
    )


def override(cfg: Config, args: argparse.Namespace) -> Config:
    """The command line wins from the config file."""
    if args.simulate:
        cfg = simulate_all(cfg)
    if args.radio:
        cfg = dataclasses.replace(cfg, radio=dataclasses.replace(cfg.radio, port=args.radio))
    if args.base_port:
        cfg = dataclasses.replace(cfg, server=dataclasses.replace(cfg.server, base_port=args.base_port, cat_port=0, audio_port=0, scope_port=0))
    return cfg


async def run(args: argparse.Namespace) -> None:
    cfg = override(load(args.config), args)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass  # Windows: Ctrl+C raises KeyboardInterrupt instead

    if cfg.web.port and args.config:
        app = WebApp(Path(args.config), lambda new: make_server(override(new, args)))
        app.panel = panel = Panel(cfg.hat, lambda: app.server, lambda: app.config.scope.source != "off")
        try:
            await app.start()
            await panel.start()
            await watchdog.run_until(stop)
        finally:
            await panel.stop()
            await app.stop()
        return
    async with make_server(cfg) as server:
        panel = Panel(cfg.hat, lambda: server, lambda: cfg.scope.source != "off")
        await panel.start()
        try:
            await watchdog.run_until(stop)
        finally:
            await panel.stop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="piscu-lan", description="Open SCU-LAN10 emulator")
    ap.add_argument("-c", "--config", help="TOML config file")
    ap.add_argument("--simulate", action="store_true", help="simulate radio, audio and scope")
    ap.add_argument("--detect", action="store_true", help="show the radio's USB devices and stop")
    ap.add_argument("--radio", help="serial port of the radio's CAT, or auto (overrides config)")
    ap.add_argument("--base-port", type=int, help="first of the four UDP ports")
    ap.add_argument("-v", "--verbose", action="count", default=0)
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    if args.detect:
        print(detect.report())
        return 0

    logging.basicConfig(
        level=logging.DEBUG if args.verbose > 1 else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    for handler in logging.getLogger().handlers:
        handler.addFilter(NoRepeats())
    try:
        # Windows' default loop stops reading a UDP socket for good after sending
        # to a client that is gone (ICMP port unreachable).
        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=loop_factory) as runner:
            runner.run(run(args))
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
