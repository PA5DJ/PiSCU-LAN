import ctypes
import sys
from pathlib import Path

import pytest

from piscu_lan import panel
from piscu_lan.config import ConfigError, HatConfig, parse
from piscu_lan.scope.sources import ScopeHealth


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_scope_health():
    clock = Clock()
    h = ScopeHealth(clock)
    assert h.state() == "none"
    h.good()
    assert h.state() == "good"
    clock.t += 2
    assert h.state() == "none"
    h.data()  # bits, but no frame in them
    assert h.state() == "bad"
    h.good()
    h.bad()
    assert h.state() == "bad"
    clock.t += 2
    h.good()
    assert h.state() == "bad"  # a bad frame shows a while
    clock.t += 2
    h.good()
    assert h.state() == "good"


def iface(root: Path, name: str, state: str, wireless=False, device=True):
    d = root / name
    d.mkdir()
    (d / "operstate").write_text(state + "\n")
    if device:
        (d / "device").mkdir()
    if wireless:
        (d / "wireless").mkdir()


def test_network_state(tmp_path):
    iface(tmp_path, "lo", "unknown", device=False)
    iface(tmp_path, "eth0", "down")
    iface(tmp_path, "wlan0", "down", wireless=True)
    assert panel.network_state(tmp_path) == "none"
    (tmp_path / "wlan0" / "operstate").write_text("up\n")
    assert panel.network_state(tmp_path) == "wifi"
    (tmp_path / "eth0" / "operstate").write_text("up\n")
    assert panel.network_state(tmp_path) == "lan"
    assert panel.network_state(tmp_path / "missing") == "none"


def test_leds():
    modes = panel.led_modes("bad", "none", False)
    assert modes == {panel.LED_SCOPE: "blink", panel.LED_NET: "off", panel.LED_BT: "off"} == panel.led_modes("none", "none", False)
    assert panel.led_values(modes, 1) == {panel.LED_SCOPE: 1, panel.LED_NET: 0, panel.LED_BT: 0}
    assert panel.led_values(modes, 0) == {panel.LED_SCOPE: 0, panel.LED_NET: 0, panel.LED_BT: 0}
    modes = panel.led_modes("good", "lan", True)
    assert set(panel.led_values(modes, 0).values()) == {1}
    wifi = panel.led_modes("good", "wifi", True)
    assert wifi == modes | {panel.LED_NET: "pulse"}
    # Two short pulses and a pause, again and again.
    assert [panel.led_values(wifi, tick)[panel.LED_NET] for tick in range(1, 17)] == [1, 0, 1, 0, 0, 0, 0, 0] * 2
    assert set(panel.led_modes("off", "none", False).values()) == {"off"}


def test_the_scope_led_is_off_only_when_the_scope_is_switched_off(monkeypatch):
    monkeypatch.setattr(panel, "HEALTH", ScopeHealth())
    on, server = [True], [object()]
    p = panel.Panel(HatConfig(), lambda: server[0], lambda: on[0])
    assert p._scope() == "none"
    panel.HEALTH.good()
    assert p._scope() == "good"
    server[0] = None
    assert p._scope() == "none"
    on[0] = False
    assert p._scope() == "off"


def test_fan_curve():
    c = panel.FanCurve(55, 70, 0.3)
    assert c.update(40) == 0
    assert c.update(55) == pytest.approx(0.3)
    assert c.update(62.5) == pytest.approx(0.65)
    assert c.update(80) == 1
    assert c.update(53) == pytest.approx(0.3)  # hysteresis: keeps running
    assert c.update(51.9) == 0
    assert c.update(53) == 0  # and stays off until fan_start


def test_pwm_fan_is_inverted(tmp_path):
    for name in ("duty_cycle", "period", "enable"):
        (tmp_path / name).write_text("0")
    fan = panel.PwmFan(tmp_path)
    assert (tmp_path / "period").read_text() == str(panel.PERIOD_NS)
    assert (tmp_path / "enable").read_text() == "1"
    fan.set(0.25)
    assert (tmp_path / "duty_cycle").read_text() == str(round(panel.PERIOD_NS * 0.75))
    fan.set(0)
    assert (tmp_path / "duty_cycle").read_text() == str(panel.PERIOD_NS)


def test_switched_fan():
    class Lines:
        values = None

        def set(self, v):
            self.values = v

    lines = Lines()
    fan = panel.SwitchedFan(lines)
    fan.set(0.5)
    assert lines.values == {panel.FAN_PWM: 0}  # GPIO low: the fan runs
    fan.set(0)
    assert lines.values == {panel.FAN_PWM: 1}


def test_hat_config():
    cfg = parse({}).hat
    assert cfg.leds and cfg.fan and cfg.fan_start < cfg.fan_full
    cfg = parse({"hat": {"leds": False, "fan_start": 50, "fan_full": 60, "fan_min": 0}}).hat
    assert not cfg.leds and cfg.fan_start == 50.0 and cfg.fan_min == 0
    with pytest.raises(ConfigError):
        parse({"hat": {"fan_start": 70, "fan_full": 60}})
    with pytest.raises(ConfigError):
        parse({"hat": {"fan_min": 1.5}})


@pytest.mark.skipif(sys.platform == "win32", reason="Linux GPIO uAPI")
def test_gpio_structures_match_the_kernel():
    from piscu_lan import gpio

    assert ctypes.sizeof(gpio._ChipInfo) == 68
    assert ctypes.sizeof(gpio._LineRequest) == 592
    assert ctypes.sizeof(gpio._LineValues) == 16
    assert gpio.GET_LINE == 0xC250B407
    assert gpio.LINE_SET_VALUES == 0xC010B40F
    assert gpio.GET_CHIPINFO == 0x8044B401
