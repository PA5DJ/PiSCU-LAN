"""The maps of VOACAP: what goes into the program, in which order, and who still wants them. The engine itself: test_voacap_engine.py."""

import asyncio
import base64
import sys
from datetime import UTC, datetime

import pytest
from test_voacap_engine import DATA, ROOT, build
from test_web import WIZARD, free_udp_base, with_app

from piscu_lan.web import voacap
from piscu_lan.web.voacap import Voacap, VoacapError, arguments, sunspots

NOW = datetime(2027, 1, 2, 15, 30, tzinfo=UTC)
Q = {"lat": 52.2, "lon": 5.5, "mhz": 14.1, "snr": 31}


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    return build(ROOT / "native" / "piscu-voacap.c", tmp_path_factory.mktemp("voacap") / "piscu-voacap.exe")


def run(test):
    asyncio.run(asyncio.wait_for(test(), 60))


async def whole(v, question, page="a"):
    while True:
        answer = v.ask(page, question, now=NOW)
        if answer["whole"]:
            return answer
        await asyncio.sleep(0.02)


def test_what_goes_in():
    args = dict(a.split("=") for a in arguments({**Q, "power": 400, "cable": 3, "toward": 360, "noise": "city", "ground": "sea", "antenna": "beam", "long": True}, NOW))
    assert (args["month"], args["hour"], args["ssn"], args["long"]) == ("1", "15", "81.4", "1")
    assert float(args["power"]) == pytest.approx(200.5, abs=0.1)
    assert (args["toward"], args["noise"], args["dielectric"], args["conductivity"], args["antenna"]) == ("0.0", "140", "81", "5", "beam")


@pytest.mark.parametrize("more", [
    {"lat": 91}, {"lat": None}, {"lat": True}, {"lat": "52"}, {"mhz": 1.9}, {"mhz": 50.1}, {"mhz": float("nan")}, {"snr": None}, {"antenna": "yagi"}, {"antenna": []}, {"ground": 3},
    {"noise": 145}, {"month": 0}, {"month": 1.0}, {"hour": 24}, {"long": 1}, {"power": 0}, {"height": 0}, {"gain": float("inf")}])  # fmt: skip
def test_what_cannot_be_asked(more):
    with pytest.raises(VoacapError):
        arguments({**Q, **more}, NOW)


def test_sunspots():
    assert sunspots(datetime(2020, 1, 1)) == 84.5 and sunspots(datetime(2040, 1, 1)) == 8
    assert sunspots(datetime(2026, 12, 29)) == 80.9 and sunspots(datetime(2030, 12, 1)) == 8
    # The month nearest by: in January December is the last one, in December January the next.
    assert "ssn=80.9" in arguments({**Q, "month": 12}, NOW)
    assert "ssn=81.4" in arguments({**Q, "month": 1}, datetime(2026, 12, 31, tzinfo=UTC))


def test_first_coarse_then_fine(program):
    async def test():
        v = Voacap(program, DATA, 2)
        assert v.ask("a", Q, now=NOW) == {"step": 0, "whole": False, "part": 0}
        steps = []
        while not steps or steps[-1]["step"] != 2:
            steps.append(v.ask("a", Q, have=steps[-1]["step"] if steps else 0, now=NOW))
            await asyncio.sleep(0.01)
        maps = {a["step"]: base64.b64decode(a["map"]) for a in steps if "map" in a}
        assert {step: len(m) for step, m in maps.items()} == {10: 19 * 36, 2: 91 * 180}
        assert sum("map" in a for a in steps) == 2 and steps[-1]["whole"]
        # The coarse points are in the fine map.
        assert all(maps[10][r * 36 + c] == maps[2][r * 5 * 180 + c * 5] for r in range(19) for c in range(36))
        again = v.ask("b", Q, now=NOW)  # kept
        assert again["whole"] and base64.b64decode(again["map"]) == maps[2]
        assert "map" not in v.ask("b", Q, have=2, now=NOW)
        await v.stop()

    run(test)


def test_another_question_breaks_off_the_one_before(program):
    async def test():
        v = Voacap(program, DATA, 1)
        v.ask("a", Q, now=NOW)
        first = v._maps[arguments(Q, NOW)]
        other = {**Q, "mhz": 21.2}
        assert (await whole(v, other))["step"] == 2
        assert not first.whole and not first.pages
        assert v._task.done() or not v._wanted(first)
        await v.stop()

    run(test)


def test_two_pages_do_not_break_off_each_other(program):
    async def test():
        v = Voacap(program, DATA, 1)
        other = {**Q, "mhz": 7.1}
        v.ask("b", other, now=NOW)
        done = asyncio.gather(whole(v, Q, "a"), whole(v, other, "b"))
        while not all(m.step for m in v._maps.values()):
            await asyncio.sleep(0.01)
        assert not any(m.whole for m in v._maps.values())  # both coarse ones came first
        assert {a["step"] for a in await done} == {2}
        await v.stop()

    run(test)


def test_a_page_that_is_gone(program, monkeypatch):
    monkeypatch.setattr(voacap, "GONE", 0.05)

    async def test():
        v = Voacap(program, DATA, 1)
        v.ask("a", {**Q, "antenna": "skyloop"}, now=NOW)
        await asyncio.wait_for(v._task, 10)
        assert not any(m.whole for m in v._maps.values())
        await v.stop()

    run(test)


def test_a_slow_pi_gets_a_less_fine_map(program, monkeypatch):
    monkeypatch.setattr(voacap, "LONGEST", 0)

    async def test():
        v = Voacap(program, DATA, 1)
        answer = await whole(v, Q)
        assert answer["step"] == 5 and len(base64.b64decode(answer["map"])) == 37 * 72
        await v.stop()

    run(test)


def test_not_more_maps_than_it_keeps(program, monkeypatch):
    monkeypatch.setattr(voacap, "KEPT", 2)

    async def test():
        v = Voacap(program, DATA, 1)
        for hour in range(5):
            v.ask("a", {**Q, "hour": hour}, now=NOW)
        assert len(v._maps) == 2
        assert (await whole(v, {**Q, "hour": 4}))["whole"]
        await v.stop()

    run(test)


def test_a_program_that_fails(program, tmp_path):
    (tmp_path / "bad").write_bytes(b"x")

    async def test():
        v = Voacap(program, tmp_path / "bad", 2)
        v.ask("a", Q, now=NOW)
        await v._task
        with pytest.raises(VoacapError, match="no coefficients"):
            v.ask("a", Q, now=NOW)
        assert v.ask("a", Q, now=NOW)["step"] == 0  # it tries again
        await v.stop()
        with pytest.raises(VoacapError, match="update"):
            Voacap(tmp_path / "none").ask("a", Q)

    run(test)


def test_over_the_web(tmp_path, program):
    async def test(app, browser, path):
        app.voacap = Voacap(program, DATA, 1)
        assert (await browser("/api/voacap", {"page": "a", "question": Q}))[0] == 401
        await browser("/api/login", {"code": "123456"})
        assert await browser("/api/settings", WIZARD | {"base_port": free_udp_base()}) == (200, {})
        for wrong in ({}, {"page": "", "question": Q}, {"page": "a"}, {"page": "a", "question": {**Q, "mhz": 144}}):
            assert (await browser("/api/voacap", wrong))[0] == 400
        status, answer = await browser("/api/voacap", {"page": "a", "question": Q})
        assert status == 200 and not answer["whole"]
        while not answer["whole"]:
            answer = (await browser("/api/voacap", {"page": "a", "question": Q}))[1]
        assert len(base64.b64decode(answer["map"])) == 91 * 180

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')


def test_the_installer_builds_it_the_same_way():
    """The flag that keeps the sums of an ARM the same as those of VOACAP."""
    script = (ROOT / "deploy" / "install.sh").read_text()
    assert 'gcc -O2 -ffp-contract=off -o "$WORK/piscu-voacap" "$src/native/piscu-voacap.c" -lm' in script
    assert str(voacap.PROGRAM).startswith(sys.prefix) and voacap.PROGRAM.with_suffix(".bin").name == DATA.name
