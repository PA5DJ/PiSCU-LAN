"""Looking a callsign up at QRZ.com. No test reaches QRZ: the answers are made here."""

import urllib.error

import pytest

from piscu_lan.web.qrz import Qrz, QrzError, home_call

from test_web import with_app


class Service:
    """Stands in for QRZ."""

    def __init__(self):
        self.asked, self.key, self.down = [], 0, False

    def __call__(self, query):
        self.asked.append(query)
        if self.down:
            raise urllib.error.URLError("no route")
        if "username" in query:
            if query["password"] != "right":
                return self.answer(f"<Error>Username/password incorrect {query['password']}</Error>")
            self.key += 1
            return self.answer(f"<Key>k{self.key}</Key>")
        if query["s"] != f"k{self.key}":
            return self.answer("<Error>Session Timeout</Error>")
        key = f"<Key>k{self.key}</Key>"
        if query["callsign"] != "K1ABC":
            return self.answer(f"<Error>Not found: {query['callsign']}</Error>{key}")
        return self.answer(key, "<call>K1ABC</call><fname>Al</fname><name>Müller</name><addr2>Boston</addr2><land>United States</land>"
                           "<grid>FN42aa</grid><dxcc>291</dxcc><cqzone>5</cqzone><ituzone>8</ituzone><state>MA</state>")  # fmt: skip

    @staticmethod
    def answer(session, call=""):
        call = f"<Callsign>{call}</Callsign>" if call else ""
        return f'<?xml version="1.0" encoding="utf-8"?><QRZDatabase xmlns="http://xmldata.qrz.com">{call}<Session>{session}</Session></QRZDatabase>'.encode()


@pytest.fixture
def qrz(tmp_path):
    q = Qrz(tmp_path / "qrz.json", Service())
    q.set_login("pa5dj", "right")
    return q


def test_look_up(qrz):
    found = qrz.look_up("k1abc")
    assert found == {"name": "Al Müller", "qth": "Boston", "country": "United States", "locator": "FN42AA", "dxcc": "291",
                     "cqz": "5", "ituz": "8", "state": "MA"}  # fmt: skip
    asked = len(qrz._fetch.asked)
    qrz.look_up("K1ABC")
    assert len(qrz._fetch.asked) == asked  # not twice
    assert qrz.look_up("PJ4/K1ABC") == {"name": "Al Müller"}  # not at home
    with pytest.raises(QrzError, match="W9XYZ is not on QRZ"):
        qrz.look_up("W9XYZ")


def test_the_session_ends(qrz):
    qrz._fetch.key = 7
    assert qrz.look_up("K1ABC")["name"] == "Al Müller"


def test_the_login(qrz, tmp_path):
    with pytest.raises(QrzError) as error:
        qrz.set_login("pa5dj", "wrong-secret")
    assert "wrong-secret" not in str(error.value) and "incorrect" in str(error.value)
    again = Qrz(tmp_path / "qrz.json", Service())
    assert again.username == "pa5dj" and again.look_up("K1ABC")  # also after a restart; the wrong one was not kept
    qrz._fetch.down = True
    with pytest.raises(QrzError, match="cannot be reached"):
        qrz.look_up("G4XYZ")
    qrz.set_login("", "")
    assert not (tmp_path / "qrz.json").exists()
    with pytest.raises(QrzError, match="login"):
        qrz.look_up("K1ABC")


@pytest.mark.parametrize("call, home", [("K1ABC", "K1ABC"), ("K1ABC/P", "K1ABC"), ("PJ4/K1ABC", "K1ABC"), ("F/PA5DJ", "PA5DJ"),
                                        ("F/PA5DJ/P", "PA5DJ"), ("PA5DJ/MM", "PA5DJ"), ("K1ABC/4", "K1ABC")])  # fmt: skip
def test_the_call_at_home(call, home):
    assert home_call(call) == home


def test_over_the_web(tmp_path, caplog):
    async def test(app, browser, path):
        app.qrz._fetch = Service()
        await browser("/api/login", {"code": app.code})
        assert (await browser("/api/logbook", {"do": "qrz", "callsign": "K1ABC"}))[0] == 400
        assert (await browser("/api/logbook", {"do": "qrz-login", "username": "pa5dj", "password": "wrong-secret"}))[0] == 400
        status, state = await browser("/api/logbook", {"do": "qrz-login", "username": "pa5dj", "password": "right"})
        assert status == 200 and state["qrz"] == "pa5dj" and "right" not in str(state)
        assert (await browser("/api/logbook", {"do": "qrz", "callsign": "K1ABC"}))[1]["qth"] == "Boston"

    with_app(tmp_path, test, '[web]\nsetup_code = "123456"\n')
    assert "wrong-secret" not in caplog.text
