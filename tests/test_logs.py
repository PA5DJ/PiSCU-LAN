"""The log files behind the page Logs."""

import logging

import pytest

from piscu_lan.web import logs
from piscu_lan.web.logs import LogFiles


@pytest.fixture
def files(tmp_path):
    handler, root = LogFiles(tmp_path / "logs"), logging.getLogger("piscu_lan")
    level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    yield handler
    root.removeHandler(handler)
    root.setLevel(level)
    handler.close()


def say(name, text, *args, level=logging.INFO):
    logging.getLogger(f"piscu_lan.{name}").log(level, text, *args)


def test_each_subject_has_its_file(files, tmp_path):
    say("web.upload", "QRZ.com: %s added", "K1ABC")
    say("web.upload", "eQSL.cc: K1ABC refused", level=logging.WARNING)
    say("web.digi", "FT8: decoding")
    say("server.ptt", "transmitting")
    assert files.read("uploads")["count"] == 2
    assert [e["log"] for e in files.read("digi")["lines"]] == ["digi"]
    assert [e["text"] for e in files.read("radio")["lines"]] == ["transmitting"]
    assert files.read()["count"] == files.read("../logbook")["count"] == 4  # an unknown name is all of them
    assert [e["text"] for e in files.read("uploads", problems=True)["lines"]] == ["eQSL.cc: K1ABC refused"]
    assert files.read("", "k1abc")["count"] == 2
    assert LogFiles(tmp_path / "logs").read("uploads")["count"] == 2  # after a restart
    files.clear()
    assert files.read() == {"count": 0, "lines": []}


def test_newest_first_and_more_lines_are_one_entry(files):
    for n in range(3):
        say("web.digi", "line %d\nmore of it", n)
    assert [e["text"] for e in files.read("digi")["lines"]] == [f"line {n}\n  more of it" for n in (2, 1, 0)]


def test_a_full_file_becomes_the_older_one(files, tmp_path, monkeypatch):
    monkeypatch.setattr(logs, "FULL", 400)
    for n in range(40):
        say("web.digi", "line %d", n)
        files.write()
    assert {f.name for f in (tmp_path / "logs").iterdir()} <= {"digi.log", "digi.old.log"}
    assert sum(f.stat().st_size for f in (tmp_path / "logs").iterdir()) < 900
    lines = files.read("digi", everything=True)["lines"]
    assert lines[0]["text"] == "line 39" and 8 < len(lines) < 40


def test_no_setup_code_and_no_trouble_with_a_bad_folder(files, tmp_path):
    say("web.app", "not set up yet: open the web interface, setup code %s", "123456")
    assert files.read()["count"] == 0
    (tmp_path / "logs").write_text("not a folder")
    say("web.app", "goes nowhere")
    assert files.read()["count"] == 0
