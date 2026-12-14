import tomllib
from pathlib import Path

import pytest

from piscu_lan.config import SIMULATE, ConfigError, load, parse

EXAMPLE = Path(__file__).parent.parent / "config" / "piscu-lan.example.toml"


def test_example_config_loads():
    cfg = load(EXAMPLE)
    assert cfg.server.base_port == 50000
    assert cfg.server.session.accounts[0].username == "defaultuser"
    assert cfg.server.session.capabilities == bytes.fromhex("0125013f51")
    assert cfg.server.poll_commands == ("RM1;",)
    assert cfg.radio.port == SIMULATE


def test_defaults_without_file():
    cfg = load(None)
    assert cfg.server.session.accounts[0].check("defaultuser", "defaultuser")
    assert cfg.server.session.on_session_end == "TX0;"


@pytest.mark.parametrize(
    "toml",
    [
        '[network]\nbase_port = "50000"',
        '[[account]]\nusername = "a"',
        '[[account]]\nusername = "a"\npassword = "x"\npassword_sha256 = "y"',
        '[session]\ncapabilities = "0102"',
        '[session]\ncapabilities = "zz"',
        '[cat]\npoll_commands = ["RM1"]',
        "[radio]\nbaudrate = true",
    ],
)
def test_bad_configs(toml):
    with pytest.raises(ConfigError):
        parse(tomllib.loads(toml))
