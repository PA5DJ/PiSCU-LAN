import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_web import free_udp_base, with_app

from piscu_lan import clock

DEPLOY = Path(__file__).parents[1] / "deploy"
# busctl on a Pi, with the clock 4.036 ms behind.
ANSWER = """{"type":"s","data":"0.debian.pool.ntp.org"}
{"type":"(uuuuittayttttbtt)","data":[0,4,4,2,-30,18920,21209,[4,237,17,204],1798661753965502,1798661753976389,1798661753976503,1798661753979318,false,19,8315]}
"""


@pytest.fixture
def files(tmp_path, monkeypatch):
    for name in ("REQUEST", "SYNCHRONIZED", "FROM_DEVICE", "SETTING"):
        monkeypatch.setattr(clock, name, tmp_path / name)
    return tmp_path


def test_state(files):
    s = clock.state(lambda: ANSWER)
    assert (s["how"], s["server"], s["offset"], s["checked"], s["own"]) == ("", "", None, None, "") and not clock.is_set()
    clock.FROM_DEVICE.touch()
    assert clock.state(lambda: ANSWER)["how"] == "device" and clock.is_set()
    clock.SYNCHRONIZED.touch()
    clock.SETTING.write_text("# From the web\n[Time]\nNTP=192.168.1.1 0.debian.pool.ntp.org\n")
    s = clock.state(lambda: ANSWER)
    assert (s["how"], s["server"], s["own"]) == ("network", "0.debian.pool.ntp.org", "192.168.1.1")
    assert s["offset"] == pytest.approx(0.004036) and abs(s["checked"] - time.time()) < 5


@pytest.mark.parametrize("answer", ["", "no", '{"data":"x"}\n{"data":[0]}', '{"data":"x"}\n[]'])
def test_no_answer_from_systemd(files, answer):
    clock.SYNCHRONIZED.touch()
    assert clock.state(lambda: answer)["offset"] is None


@pytest.mark.parametrize("name", ["192.168.1.1", "pool.ntp.org", "router", "fd00::1", "2001:db8::1", ""])
def test_a_server_of_ones_own(files, name):
    clock.use_server(f" {name} ")
    assert clock.REQUEST.read_text() == f"server {name}".strip() + "\n"


@pytest.mark.parametrize("name", ["a b", "a\nb", "-x", "x;reboot", "$(x)", "é", "a" * 300, ".", "x/y"])
def test_not_a_server(files, name):
    with pytest.raises(clock.ClockError):
        clock.use_server(name)
    assert not clock.REQUEST.exists()


def test_the_time_of_a_device(files):
    clock.shift(12.3456789)
    assert clock.REQUEST.read_text() == "shift 12.345679\n"
    for wrong in (None, "1", True, math.nan, math.inf, -9e9, 9e9):
        with pytest.raises(clock.ClockError):
            clock.shift(wrong)
    clock.SYNCHRONIZED.touch()
    with pytest.raises(clock.ClockError, match="already"):
        clock.shift(1)


def test_over_the_web(tmp_path, files):
    async def test(app, browser, path):
        assert (await browser("/api/time"))[0] == 401 and (await browser("/api/time", {"shift": 1}))[0] == 401
        assert (await browser("/api/login", {"code": "123456"}))[0] == 200
        s = (await browser("/api/time"))[1]
        assert s["how"] == "" and abs(s["now"] - time.time()) < 5
        assert (await browser("/api/time", {"shift": 2.5}))[0] == 200 and clock.REQUEST.read_text() == "shift 2.500000\n"
        assert (await browser("/api/time", {"server": "a b"}))[0] == 400 and (await browser("/api/time", {}))[0] == 400
        assert (await browser("/api/time", {"server": "router"}))[0] == 200 and clock.REQUEST.read_text() == "server router\n"

    (tmp_path / "app").mkdir()
    with_app(tmp_path / "app", test, '[web]\nsetup_code = "123456"\n[network]\nbase_port = %d\n' % free_udp_base())


def test_the_paths_are_the_same_in_deploy():
    script, unit = ((DEPLOY / f"piscu-lan-clock.{x}").read_text("utf-8") for x in ("sh", "path"))
    assert "REQUEST=/run/piscu-lan/clock\n" in script and "PathExists=/run/piscu-lan/clock\n" in unit
    source = Path(clock.__file__).read_text("utf-8")
    for path in ("/run/piscu-lan/clock", "/run/piscu-lan-clock", "/run/systemd/timesync/synchronized", "/etc/systemd/timesyncd.conf.d/piscu-lan.conf"):
        assert f'Path("{path}")' in source and path in script
    install = (DEPLOY / "install.sh").read_text("utf-8")
    assert install.count("piscu-lan-clock.path") == 2 and "{ssh,clock,bluetooth,hotspot,power}" in install and "/usr/local/sbin/piscu-lan-clock" in install


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("awk"), reason="needs a Linux shell")
@pytest.mark.parametrize("request_, sync, done", [
    ("shift 3600.5", False, "date"), ("shift 3600.5", True, ""), ("shift 1;reboot", False, ""), ("shift -9999999999", False, ""),
    ("server router", False, "NTP=router 0.debian"), ("server", False, "restart"), ("server $(x)", False, ""), ("nonsense", False, ""),
])  # fmt: skip
def test_the_script(tmp_path, request_, sync, done):
    text = (DEPLOY / "piscu-lan-clock.sh").read_text("utf-8")
    text = re.sub(r"(?<![\w.])/(run|etc)/", lambda m: f"{tmp_path}/{m[1]}/", text)
    (tmp_path / "run/piscu-lan").mkdir(parents=True)
    (tmp_path / "run/systemd/timesync").mkdir(parents=True)
    (tmp_path / "bin").mkdir()
    for name in ("systemctl", "date"):
        real = shutil.which(name) or "true"
        (tmp_path / "bin" / name).write_text(f'#!/bin/bash\n[ "${{1#+}}" = "$1" ] || exec {real} "$@"\necho "{name} $*" >> {tmp_path}/calls\n')
        (tmp_path / "bin" / name).chmod(0o755)
    if sync:
        (tmp_path / "run/systemd/timesync/synchronized").touch()
    (tmp_path / "run/piscu-lan/clock").write_text(request_ + "\n")
    out = subprocess.run(["bash", "-c", text], env=os.environ | {"PATH": f"{tmp_path}/bin:{os.environ['PATH']}"}, capture_output=True, text=True)
    calls = (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""
    setting = tmp_path / "etc/systemd/timesyncd.conf.d/piscu-lan.conf"
    assert not (tmp_path / "run/piscu-lan/clock").exists() and (out.returncode == 0) == bool(done), out.stderr
    assert done in calls + (setting.read_text() if setting.exists() else "") and (done or not calls)
    if done == "date":
        assert abs(float(calls.split("@")[1]) - time.time() - 3600.5) < 2 and (tmp_path / "run/piscu-lan-clock").exists()
