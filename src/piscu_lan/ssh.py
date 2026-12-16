"""Switching SSH on or off from the web interface.

It needs root, so PiSCU-LAN only writes a request; systemd (piscu-lan-ssh.path) runs
deploy/piscu-lan-ssh.sh. Switching it on gives the user "pi" the password "pisculan" if it has
no password yet (Raspberry Pi OS comes with a pi without one); that password has to be changed at the
first login.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

REQUEST = Path("/run/piscu-lan/ssh")
USER = "pi"
PASSWORD = "pisculan"


class SshError(Exception):
    pass


def _active() -> bool:
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", "ssh"], timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _has_user() -> bool:
    try:
        import pwd  # Linux only

        pwd.getpwnam(USER)
    except (ImportError, KeyError):
        return False
    return True


def state(active: Callable[[], bool] = _active, has_user: Callable[[], bool] = _has_user) -> dict:
    return {"on": active(), "user": USER, "user_exists": has_user(), "password": PASSWORD}


def request(on: object, file: Path = REQUEST) -> None:
    if not isinstance(on, bool):
        raise SshError("say on or off")
    try:
        file.write_text("on" if on else "off")
    except OSError as exc:
        raise SshError(f"cannot switch SSH: {exc.strerror}") from None
