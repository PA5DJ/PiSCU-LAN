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
    assert cfg.server.poll_commands == ("RM0;",)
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


def test_audio_and_scope_config():
    cfg = parse(
        tomllib.loads(
            '[audio]\nsource = "alsa"\ndevice = "hw:1"\n'
            '[scope]\nsource = "ft4222"\nmax_fps = 20\ntransform = "invert"\n'
        )
    )
    assert (cfg.audio.source, cfg.audio.device) == ("alsa", "hw:1")
    assert (cfg.scope.source, cfg.scope.max_fps, cfg.scope.transform) == ("ft4222", 20.0, "invert")
    assert load(None).audio.device == "auto"


@pytest.mark.parametrize(
    "toml",
    ['[audio]\nsource = "pulse"', '[audio]\nsource = "wav"', '[scope]\ntransform = "flip"'],
)
def test_bad_audio_scope_configs(toml):
    with pytest.raises(ConfigError):
        parse(tomllib.loads(toml))


def test_acc_scope_config():
    cfg = parse(tomllib.loads('[scope]\nsource = "acc"\ngpio = 5\n'))  # gpio is from an older version
    assert cfg.scope.source == "acc" and not hasattr(cfg.scope, "gpio")


def test_tx_audio_and_safety_config():
    cfg = parse(tomllib.loads('[audio]\ntx = "alsa"\ntx_device = "hw:2"\n[safety]\nmax_tx_seconds = 60\nlink_timeout = 0\n'))
    assert (cfg.audio.tx, cfg.audio.tx_device, cfg.audio.tx_buffer_ms) == ("alsa", "hw:2", 200)
    assert (cfg.server.session.ptt.max_tx, cfg.server.session.ptt.link_timeout) == (60.0, 0.0)
    assert parse({"audio": {"source": "alsa"}}).audio.tx == "alsa"  # both directions
    default = load(None)
    assert default.audio.tx == "off"
    assert (default.server.session.ptt.max_tx, default.server.session.ptt.link_timeout) == (180.0, 2.5)


@pytest.mark.parametrize(
    "toml",
    ['[audio]\ntx = "wav"', '[audio]\ntx = "simulate"', "[audio]\ntx_buffer_ms = 5", "[safety]\nmax_tx_seconds = -1"],
)
def test_bad_tx_configs(toml):
    with pytest.raises(ConfigError):
        parse(tomllib.loads(toml))


def test_config_for_the_pi_loads():
    text = (EXAMPLE.parent.parent / "deploy" / "piscu-lan.toml").read_text()
    cfg = parse(tomllib.loads(text))
    assert cfg.radio.port == "auto"
    assert (cfg.audio.source, cfg.audio.device, cfg.audio.tx, cfg.audio.tx_device) == ("alsa", "auto", "alsa", "auto")
    assert cfg.scope.source == "acc"
    assert (cfg.web.port, cfg.web.setup_code) == (80, "@SETUP_CODE@")  # filled in by install.sh
