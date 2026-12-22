"""HTTPS: the Pi's own certificate, HTTP sending browsers on, and the cookie only over HTTPS."""

import asyncio
import shutil
import socket
import ssl

import pytest

from piscu_lan.config import ConfigError, parse
from piscu_lan.web import tls
from piscu_lan.web.app import WebApp
from piscu_lan.web.http import Request

from test_web import build

needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is not installed")


def free_tcp_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("web", [
    {"port": 80, "https_port": 80},
    {"port": 0, "https_port": 443},
    {"port": 80, "https_port": 70000},
])
def test_bad_https_settings(web):
    with pytest.raises(ConfigError):
        parse({"web": web})


def test_https_is_off_unless_asked():
    assert parse({"web": {"port": 80}}).web.https_port == 0
    assert parse({"web": {"port": 80, "https_port": 443}}).web.https_port == 443


@needs_openssl
def test_the_certificate_is_made_once(tmp_path):
    crt, key = tls.ensure_certificate(tmp_path)
    text = crt.read_text()
    assert tls.ensure_certificate(tmp_path) == (crt, key) and crt.read_text() == text  # kept
    assert len(tls.fingerprint(crt).split(":")) == 32
    assert not list(tmp_path.glob("*.new"))


def test_no_openssl_means_plain_http(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert tls.ensure_certificate(tmp_path) is None


@needs_openssl
def test_https_and_the_way_there(tmp_path):
    path = tmp_path / "piscu-lan.toml"
    path.write_text("")
    http_port, https_port = free_tcp_port(), free_tcp_port()

    async def main():
        app = WebApp(path, build, probe=lambda: {})
        app.config = parse({"web": {"bind": "127.0.0.1", "port": http_port, "https_port": https_port}})
        await app.start()
        try:
            assert (tmp_path / "web.crt").is_file() and app.fingerprint
            # HTTPS works, with the Pi's own certificate.
            client = ssl.create_default_context()
            client.check_hostname, client.verify_mode = False, ssl.CERT_NONE
            r, w = await asyncio.open_connection("127.0.0.1", https_port, ssl=client)
            w.write(b"GET /api/state HTTP/1.1\r\nHost: pi\r\n\r\n")
            answer = await r.read()
            w.close()
            assert answer.startswith(b"HTTP/1.1 200 ")
            # Plain HTTP from another machine: sent on to HTTPS, same host and path.
            far = Request("GET", "/api/state", {"host": "piscu-lan.local"}, client="192.168.1.20")
            sent = await app._to_https(far)
            assert sent.status == 307 and sent.headers["Location"] == f"https://piscu-lan.local:{https_port}/api/state"
            far = Request("GET", "/", {"host": "[fe80::1]:80"}, client="fe80::2")
            assert (await app._to_https(far)).headers["Location"] == f"https://[fe80::1]:{https_port}/"
            # From the Pi itself (an SSH tunnel): served over plain HTTP.
            r, w = await asyncio.open_connection("127.0.0.1", http_port)
            w.write(b"GET /api/state HTTP/1.1\r\nHost: localhost:8080\r\n\r\n")
            answer = await r.read()
            w.close()
            assert answer.startswith(b"HTTP/1.1 200 ")
        finally:
            await app.stop()

    asyncio.run(main())


def test_the_login_cookie_is_secure_over_https(tmp_path):
    (tmp_path / "piscu-lan.toml").write_text("")
    app = WebApp(tmp_path / "piscu-lan.toml", build, probe=lambda: {})
    assert "; Secure" in app._log_in("op", secure=True).headers["Set-Cookie"]
    assert "; Secure" not in app._log_in("op").headers["Set-Cookie"]
