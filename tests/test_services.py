"""What goes to QRZ.com, HRDLog.net, eQSL.cc and Club Log, and what their answers mean. Nothing goes out."""

import json
from email import message_from_bytes
from urllib.parse import parse_qs, quote, quote_plus

import pytest

from piscu_lan.web import services
from piscu_lan.web.services import clean, read, record, request

NASTY = "p&ss#w+rd <é> %41"
SETUP = {"QRZAPI": NASTY, "HrdLogCode": NASTY, "EqslPassword": NASTY, "ClubLogToken": "cl_token"}
LOGGED = {"station": "PA5DJ", "callsign": "K1ABC", "start": "2026-12-31 18:45:07", "end": "2026-12-31 18:46:30", "band": "20m", "freq": "14080500",
          "mode": "MFSK", "submode": "FT4", "sent": "-07", "received": "+03", "locator": "FN42", "my_locator": "JO22TC"}  # fmt: skip


def test_the_record():
    text = services.adif(record(LOGGED))
    assert text == ("<STATION_CALLSIGN:5>PA5DJ<CALL:5>K1ABC<QSO_DATE:8>20261231<TIME_ON:6>184507<BAND:3>20m<FREQ:9>14.080500<MODE:4>MFSK"
                    "<SUBMODE:3>FT4<RST_SENT:3>-07<RST_RCVD:3>+03<GRIDSQUARE:4>FN42<EOR>")  # fmt: skip
    assert "FREQ" not in record(LOGGED | {"freq": ""})


@pytest.mark.parametrize("service", services.NAMES)
def test_no_login_in_the_address(service):
    url, body, headers = request(service, record(LOGGED), SETUP)
    assert url == services.URLS[service] and url.startswith("https://") and "?" not in url
    assert headers["User-Agent"].startswith("PiSCU-LAN/") and len(headers["User-Agent"]) <= 128 and isinstance(body, bytes)


def test_qrz_and_hrdlog_requests():
    body = parse_qs(request("qrz", record(LOGGED), SETUP)[1].decode(), strict_parsing=True)
    assert body["KEY"] == [NASTY] and body["ACTION"] == ["INSERT"] and body["ADIF"][0].count("<EOR>") == 1 and len(body) == 3
    body = parse_qs(request("hrdlog", record(LOGGED), SETUP)[1].decode())
    assert body["Callsign"] == ["PA5DJ"] and body["Code"] == [NASTY] and "<TIME_ON:6>184507" in body["ADIFData"][0]
    assert parse_qs(request("hrdlog", record(LOGGED), SETUP | {"HrdLogCallsign": "PA5X"})[1].decode())["Callsign"] == ["PA5X"]


def test_eqsl_request():
    _, body, headers = request("eqsl", record(LOGGED), SETUP | {"EqslQthNickname": "Home"})
    parts = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True).decode()
             for p in message_from_bytes(f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode() + body).get_payload()}  # fmt: skip
    assert parts["EQSL_USER"] == "PA5DJ" and parts["EQSL_PSWD"] == NASTY
    file = parts["Filename"]
    assert "<EOH>" in file and "<TIME_ON:4>1845" in file and "<APP_EQSL_QTH_NICKNAME:4>Home" in file and "<EOR>" in file
    assert "MY_GRIDSQUARE" not in file and NASTY not in file


def test_clublog_request():
    _, body, headers = request("clublog", record(LOGGED), SETUP)
    assert headers["Authorization"] == "Bearer cl_token" and "cl_token" not in body.decode()
    assert json.loads(body) == {"call": "PA5DJ", "dxcall": "K1ABC", "datetime": "2026-12-31T18:45:07Z", "band": "20m", "mode": "MFSK", "submode": "FT4",
                                "freq": "14.080500", "rst_sent": "-07", "rst_rcvd": "+03", "grid": "FN42"}  # fmt: skip


@pytest.mark.parametrize(("service", "status", "text", "kind", "number"), [
    ("qrz", 200, "RESULT=OK&LOGID=130877825&COUNT=1", "added", "130877825"),
    ("qrz", 200, "COUNT=1&LOGIDS=12&RESULT=OK", "added", "12"),
    ("qrz", 200, "STATUS=FAIL&RESULT=FAIL&REASON=Unable to add QSO to database: duplicate&EXTENDED=", "duplicate", ""),
    ("qrz", 200, "RESULT=FAIL&REASON=wrong station_callsign for this logbook", "refused", ""),
    ("qrz", 200, "RESULT=FAIL&REASON=invalid api key xyz", "login", ""),
    ("qrz", 200, "RESULT=AUTH", "login", ""),
    ("hrdlog", 200, "<HrdLog><NewEntry><insert>1</insert><id>345</id></NewEntry></HrdLog>", "added", "345"),
    ("hrdlog", 200, "<HrdLog><NewEntry><insert>0</insert></NewEntry></HrdLog>", "duplicate", ""),
    ("hrdlog", 200, "<HrdLog><NewEntry><error>Unknown user</error></NewEntry></HrdLog>", "login", ""),
    ("hrdlog", 200, "<HrdLog><NewEntry><error>Invalid date</error></NewEntry></HrdLog>", "refused", ""),
    ("eqsl", 200, "<BODY>Result: 1 out of 1 records added<BR></BODY>", "added", ""),
    ("eqsl", 200, "Warning: Y=2026 Bad record: Duplicate<BR>Result: 0 out of 1 records added", "duplicate", ""),
    ("eqsl", 200, "Warning: 1 Bad Mode<BR>Result: 0 out of 1 records added", "refused", ""),
    ("eqsl", 200, "Error: No match on eQSL_User/eQSL_Pswd<BR>", "login", ""),
    ("eqsl", 200, "Error: The site is down for maintenance", "later", ""),
    ("clublog", 201, '{"status": "created", "qsoid": 77}', "added", "77"),
    ("clublog", 201, '{"data": {"status": "created", "qsoid": 77}}', "added", "77"),
    ("clublog", 201, '{"status": "created", "qsoid": null}', "login", ""),
    ("clublog", 200, '{"status": "duplicate"}', "duplicate", ""),
    ("clublog", 200, '{"status": "updated"}', "added", ""),
    ("clublog", 401, '{"error": {"code": "x", "message": "Bad token"}}', "login", ""),
    ("clublog", 403, "", "login", ""),
    ("clublog", 422, '{"message": "Bad band"}', "refused", ""),
])  # fmt: skip
def test_answers(service, status, text, kind, number):
    answer = read(service, status, "", text)
    assert (answer.kind, answer.id) == (kind, number)


@pytest.mark.parametrize("service", services.NAMES)
def test_odd_answers(service):
    for text in ("", "<html>Welcome", "{", "[1]", '"x"', "RESULT=", "<insert>"):
        assert read(service, 200, "", text).kind == "unknown", text
    for status in (301, 302, 404):
        assert read(service, status, "", "").kind == "unknown"
    assert read(service, 503, "", "").kind == "later"
    assert read(service, 429, "90", "").wait == 90 and read(service, 429, "Fri, 1 Jan", "").wait == 0 and read(service, 429, "9" * 9, "").wait == 86400


def test_no_login_in_what_is_said():
    for form in (NASTY, quote(NASTY), quote(NASTY, safe=""), quote_plus(NASTY), quote_plus(NASTY).lower(), "p&amp;ss#w+rd &lt;é&gt; %41"):
        assert "ss" not in clean(f"key {form} is wrong", SETUP), form
    assert clean("<b>a</b>\n  b", {}) == "a b" and len(clean("x" * 999, {})) == 201
