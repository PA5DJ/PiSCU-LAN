"""Status LEDs and fan of the PiSCU-LAN HAT (v1.2).

LEDs (the fourth, PWR, is on the 5 V and needs no software):

* SCOPE (GPIO 22): on while good frames come in, blinks while there is no signal or the frames
  go wrong (see :class:`~piscu_lan.scope.sources.ScopeHealth`), off with the scope switched off.
* LAN/WIFI (GPIO 27): on with a cable, two short pulses every two seconds with Wi-Fi only, off without a network.
* BT (GPIO 17): on while a device is connected over Bluetooth.

The fan (4-wire, on the break-off part) follows the CPU temperature. Its PWM line is
driven through a FET (open drain), so it is inverted: high on GPIO 13 slows the fan,
and a Pi that is off or starting lets it run at full speed. With hardware PWM
(``dtoverlay=pwm,pin=13,func=4``) at 25 kHz the speed is set in steps; without, the
fan is switched on and off. The tacho (GPIO 6) gives two pulses a turn.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from .config import HatConfig
from .scope.sources import HEALTH

log = logging.getLogger(__name__)

LED_SCOPE, LED_NET, LED_BT = 22, 27, 17
FAN_PWM, FAN_TACH = 13, 6
TICK = 0.25  # LED update; blinking at 2 Hz
PULSE_TICKS = 8  # two pulses, then a pause: 2 s together
FAN_EVERY = 2.0  # seconds between temperature readings
HYSTERESIS = 3.0  # degrees
PERIOD_NS = 40_000  # 25 kHz, as fans want it
PULSES_PER_TURN = 2
SYS_NET = Path("/sys/class/net")
THERMAL = Path("/sys/class/thermal/thermal_zone0/temp")
SYS_PWM = Path("/sys/class/pwm")
SYS_HWMON = Path("/sys/class/hwmon")
#: The sensors of a Pi besides the processor, by the name of their driver.
SENSORS = {"rp1_adc": "I/O chip (RP1)"}
#: The PWM block that can drive GPIO 13: Pi 3 / Zero 2 W (3f20c000), Pi 4 (fe20c000), Pi 5's RP1 PWM0.
PWM_DEVICE = re.compile(r"(20c000|1f00098000)\.pwm$")
PWM_CHANNEL = 1  # GPIO 13 is channel 1 on all of them


def network_state(root: Path = SYS_NET) -> str:
    """"lan" with a cable that is up, else "wifi" when connected to Wi-Fi, else "none"."""
    wired = wifi = False
    try:
        devices = list(root.iterdir())
    except OSError:
        return "none"
    for dev in devices:
        if not (dev / "device").exists():  # lo, bridges, tunnels
            continue
        try:
            up = (dev / "operstate").read_text().strip() == "up"
        except OSError:
            continue
        if up and ((dev / "wireless").exists() or (dev / "phy80211").exists()):
            wifi = True
        elif up:
            wired = True
    return "lan" if wired else "wifi" if wifi else "none"


def led_modes(scope: str, network: str, bluetooth: bool) -> dict[int, str]:
    """Per LED: "on", "off", "blink" or "pulse"."""
    return {
        LED_SCOPE: {"good": "on", "off": "off"}.get(scope, "blink"),
        LED_NET: {"lan": "on", "wifi": "pulse"}.get(network, "off"),
        LED_BT: "on" if bluetooth else "off",
    }


def led_values(modes: dict[int, str], tick: int) -> dict[int, int]:
    """What each LED is now; ``tick`` goes up by one every TICK."""
    now = {"on": 1, "blink": tick % 2, "pulse": int(tick % PULSE_TICKS in (1, 3))}
    return {gpio: now.get(mode, 0) for gpio, mode in modes.items()}


class FanCurve:
    """Speed (0 to 1) from the temperature: off below ``start`` (with hysteresis),
    ``low`` at ``start``, rising to full at ``full``."""

    def __init__(self, start: float, full: float, low: float) -> None:
        self.start, self.full, self.low = start, full, low
        self.speed = 0.0

    def update(self, temp: float) -> float:
        if temp >= self.start:
            rise = min(1.0, (temp - self.start) / (self.full - self.start))
            speed = self.low + (1.0 - self.low) * rise
        elif temp > self.start - HYSTERESIS and self.speed > 0:
            speed = self.low
        else:
            speed = 0.0
        self.speed = speed
        return speed


def cpu_temperature(path: Path = THERMAL) -> float:
    return int(path.read_text()) / 1000


def _number(path: Path) -> int | None:
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return None


def temperatures(thermal: Path = THERMAL, hwmon: Path = SYS_HWMON) -> dict:
    """For the page Status, also without the HAT: what is measured in the Pi itself (degrees C), and the speed of a fan on the Pi 5's
    own connector, None without one."""
    found, own = [("Processor", _number(thermal))], None
    for device in sorted(hwmon.glob("hwmon*")):
        try:
            name = (device / "name").read_text().strip()
        except OSError:
            continue
        if name in SENSORS:
            found.append((SENSORS[name], _number(device / "temp1_input")))
        elif name == "pwmfan":
            own = _number(device / "fan1_input")
    return {"temperatures": [(name, round(value / 1000, 1)) for name, value in found if value is not None], "own_fan": own}


def find_pwm(root: Path = SYS_PWM, wait: float = 2.0) -> Path | None:
    """The sysfs PWM channel on GPIO 13, exported; None without the pwm overlay."""
    for chip in sorted(root.glob("pwmchip*")):
        if not PWM_DEVICE.search(os.path.realpath(chip / "device")):
            continue
        channel = chip / f"pwm{PWM_CHANNEL}"
        if not channel.exists():
            (chip / "export").write_text(str(PWM_CHANNEL))
        # udev gives the gpio group access a moment after the export.
        until = time.monotonic() + wait
        while not os.access(channel / "duty_cycle", os.W_OK) and time.monotonic() < until:
            time.sleep(0.1)
        return channel
    return None


class PwmFan:
    """Fan speed through hardware PWM. Inverted: duty = 1 - speed."""

    mode = "pwm"

    def __init__(self, channel: Path) -> None:
        self.channel = channel
        (channel / "duty_cycle").write_text("0")
        (channel / "period").write_text(str(PERIOD_NS))
        self.set(1.0)
        (channel / "enable").write_text("1")

    def set(self, speed: float) -> None:
        (self.channel / "duty_cycle").write_text(str(round(PERIOD_NS * (1.0 - speed))))

    def close(self) -> None:
        self.set(1.0)  # left running, at full speed


class SwitchedFan:
    """Without hardware PWM: on or off. Inverted: GPIO high stops the fan."""

    mode = "on-off"

    def __init__(self, lines) -> None:
        self.lines = lines

    def set(self, speed: float) -> None:
        self.lines.set({FAN_PWM: 0 if speed > 0 else 1})

    def close(self) -> None:
        self.lines.close()  # an input again: the HAT's pull-down runs the fan at full speed


class Panel:
    """Runs the LEDs and the fan. ``server()`` gives the running SCU-LAN server, or None."""

    def __init__(self, cfg: HatConfig, server: Callable[[], object | None], scope_on: Callable[[], bool]) -> None:
        self.cfg = cfg
        self.server = server
        self.scope_on = scope_on
        self.curve = FanCurve(cfg.fan_start, cfg.fan_full, cfg.fan_min)
        self.leds = None
        self.fan = None
        self.tacho = None
        self.temp: float | None = None
        self.rpm: int | None = None
        self.modes: dict[int, str] = {}
        self._pulses = 0
        self._counted_at = time.monotonic()
        self._task: asyncio.Task | None = None

    # ----------------------------------------------------------- hardware

    def _open(self) -> None:
        try:
            from . import gpio
        except ImportError:  # not Linux
            log.info("HAT: no GPIO on this system")
            return
        if self.cfg.leds:
            try:
                self.leds = gpio.Lines([LED_SCOPE, LED_NET, LED_BT], gpio.FLAG_OUTPUT, "piscu-lan leds", (0, 0, 0))
            except OSError as exc:
                log.warning("HAT LEDs: %s", exc)
        if not self.cfg.fan:
            return
        try:
            channel = find_pwm()
            self.fan = PwmFan(channel) if channel else None
        except OSError as exc:
            log.warning("HAT fan PWM: %s", exc)
        if self.fan is None:
            try:
                self.fan = SwitchedFan(gpio.Lines([FAN_PWM], gpio.FLAG_OUTPUT, "piscu-lan fan", (0,)))
            except OSError as exc:
                log.warning("HAT fan: %s", exc)
        try:
            flags = gpio.FLAG_INPUT | gpio.FLAG_EDGE_FALLING | gpio.FLAG_BIAS_PULL_UP
            self.tacho = gpio.Lines([FAN_TACH], flags, "piscu-lan tacho")
        except OSError as exc:
            log.warning("HAT fan tacho: %s", exc)
        if self.fan is not None:
            log.info("HAT fan: %s, on at %.0f C, full at %.0f C", self.fan.mode, self.cfg.fan_start, self.cfg.fan_full)

    def _close(self) -> None:
        if self.leds is not None:
            self.leds.set({LED_SCOPE: 0, LED_NET: 0, LED_BT: 0})
            self.leds.close()
            self.leds = None
        if self.fan is not None:
            self.fan.close()
            self.fan = None
        if self.tacho is not None:
            self.tacho.close()
            self.tacho = None

    # ------------------------------------------------------------- running

    async def start(self) -> None:
        await asyncio.to_thread(self._open)
        if self.tacho is not None:
            asyncio.get_running_loop().add_reader(self.tacho.fd, self._count)
        if self.leds is not None or self.fan is not None:
            self._task = asyncio.create_task(self._run(), name="hat")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self.tacho is not None:
            asyncio.get_running_loop().remove_reader(self.tacho.fd)
        self._close()

    def _count(self) -> None:
        self._pulses += self.tacho.read_events()

    async def _run(self) -> None:
        tick, next_fan = 0, 0.0
        while True:
            tick += 1
            if self.leds is not None:
                self.modes = led_modes(self._scope(), network_state(), self._bluetooth())
                try:
                    self.leds.set(led_values(self.modes, tick))
                except OSError as exc:
                    log.warning("HAT LEDs: %s", exc)
            now = time.monotonic()
            if self.fan is not None and now >= next_fan:
                next_fan = now + FAN_EVERY
                self._fan_step(now)
            await asyncio.sleep(TICK)

    def _fan_step(self, now: float) -> None:
        try:
            self.temp = cpu_temperature()
            self.fan.set(self.curve.update(self.temp))
        except (OSError, ValueError) as exc:
            log.warning("HAT fan: %s", exc)
        if self.tacho is not None:
            seconds = max(now - self._counted_at, 1e-3)
            self.rpm = round(self._pulses / PULSES_PER_TURN / seconds * 60)
            self._pulses, self._counted_at = 0, now

    def _scope(self) -> str:
        if not self.scope_on():
            return "off"
        return HEALTH.state() if self.server() is not None else "none"

    def _bluetooth(self) -> bool:
        server = self.server()
        link = getattr(server, "bluetooth", None)
        return bool(link is not None and link.connected())

    def status(self) -> dict:
        return {
            "leds": {name: self.modes.get(gpio, "off") for name, gpio in
                     (("scope", LED_SCOPE), ("network", LED_NET), ("bluetooth", LED_BT))} if self.leds else None,
            "fan": self.fan.mode if self.fan is not None else "",
            "fan_speed": round(self.curve.speed, 2),
            "temperature": self.temp,
            "rpm": self.rpm,
            "fan_start": self.cfg.fan_start,
        }
