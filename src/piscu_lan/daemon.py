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
from .cat import SerialTransport, SimulatedRadio
from .config import SIMULATE, ConfigError, load
from .server.udp import ScuLanServer

log = logging.getLogger("piscu_lan")


async def run(args: argparse.Namespace) -> None:
    cfg = load(args.config)
    if args.simulate:
        cfg = dataclasses.replace(cfg, radio=dataclasses.replace(cfg.radio, port=SIMULATE))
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

    async with ScuLanServer(cfg.server, radio):
        await stop.wait()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="piscu-lan", description="Open SCU-LAN10 emulator")
    ap.add_argument("-c", "--config", help="TOML config file")
    ap.add_argument("--simulate", action="store_true", help="use a simulated radio")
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
