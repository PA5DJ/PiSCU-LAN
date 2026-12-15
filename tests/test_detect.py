"""Finding the radio's CAT port and audio interface."""

from types import SimpleNamespace

import pytest

from piscu_lan.audio import AplayAudio, ArecordAudio
from piscu_lan.detect import DetectError, find_audio_device, find_cat_port, parse_usb_cards


def port(device, interface=None, description="n/a", location=None, vid=0x10C4, pid=0xEA70):
    return SimpleNamespace(
        device=device, interface=interface, description=description, location=location, vid=vid, pid=pid
    )


LINUX = [
    port("/dev/ttyUSB1", "Standard Com Port", location="1-1.2:1.1"),
    port("/dev/ttyUSB0", "Enhanced Com Port", location="1-1.2:1.0"),
    port("/dev/ttyACM0", "USB JTAG/serial debug unit", vid=0x303A, pid=0x1001),
]
WINDOWS = [
    port("COM4", description="Silicon Labs Dual CP2105 USB to UART Bridge: Standard COM Port (COM4)"),
    port("COM5", description="Silicon Labs Dual CP2105 USB to UART Bridge: Enhanced COM Port (COM5)"),
]
UNNAMED = [port("/dev/ttyUSB3", location="1-1:1.1"), port("/dev/ttyUSB2", location="1-1:1.0")]


@pytest.mark.parametrize("ports, cat", [(LINUX, "/dev/ttyUSB0"), (WINDOWS, "COM5"), (UNNAMED, "/dev/ttyUSB2")])
def test_cat_is_the_enhanced_port(ports, cat):
    assert find_cat_port(ports) == cat
    assert find_cat_port(reversed(ports)) == cat


def test_standard_port_is_never_a_fallback():
    for only in (LINUX[0], WINDOWS[0], UNNAMED[0], port("/dev/ttyUSB9")):
        with pytest.raises(DetectError):
            find_cat_port([only])


def test_two_radios_need_a_choice():
    with pytest.raises(DetectError, match="several"):
        find_cat_port([*LINUX, port("/dev/ttyUSB2", "Enhanced Com Port")])


CARDS = """\
 0 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0
                      vc4-hdmi-0
 1 [CODEC          ]: USB-Audio - USB Audio CODEC
                      Burr-Brown from TI USB Audio CODEC at usb-0000:01:00.0-1.2, full speed
"""


def test_audio_is_the_usb_card(tmp_path):
    f = tmp_path / "cards"
    f.write_text(CARDS)
    assert find_audio_device(f) == "plughw:CARD=CODEC,DEV=0"
    f.write_text(CARDS + " 2 [Headset        ]: USB-Audio - Headset\n")
    assert parse_usb_cards(f.read_text()) == ["CODEC", "Headset"]
    with pytest.raises(DetectError, match="several"):
        find_audio_device(f)
    f.write_text("--- no soundcards ---\n")
    with pytest.raises(DetectError, match="no USB"):
        find_audio_device(f)
    with pytest.raises(DetectError):
        find_audio_device(tmp_path / "missing")


def test_record_and_play_use_the_same_found_card(monkeypatch):
    for module in ("sources", "sinks"):
        monkeypatch.setattr(f"piscu_lan.audio.{module}.find_audio_device", lambda: "plughw:CARD=X,DEV=0")
    for audio in (ArecordAudio(), AplayAudio()):
        argv = audio._argv()
        assert argv[argv.index("-D") + 1] == "plughw:CARD=X,DEV=0"
    assert "hw:3" in ArecordAudio("hw:3")._argv()


def test_arecord_delivers_every_packet_at_once():
    argv = ArecordAudio("hw:3")._argv()
    assert argv[argv.index("-F") + 1] == "10000"  # microseconds: one 10 ms packet
