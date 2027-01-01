"""HTTPS: the Pi's own certificate, HTTP sending browsers on, and the cookie only over HTTPS."""

import asyncio
import json
import os
import shutil
import socket
import ssl
import subprocess
import time

import pytest

from piscu_lan.config import ConfigError, parse
from piscu_lan.web import tls
from piscu_lan.web.app import WebApp
from piscu_lan.web.http import HttpError, Request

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


@pytest.fixture
def named(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "piscu-lan")
    monkeypatch.setattr(tls, "addresses", lambda: ["127.0.0.1", "192.168.1.50", "8.8.8.8"])


def openssl(*args, cwd):
    return subprocess.run(["openssl", *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@needs_openssl
def test_the_certificate_to_trust(tmp_path, named):
    made = tls.make_trusted(tmp_path)
    assert made.names == ["piscu-lan", "piscu-lan.local", "192.168.1.50"]  # no address of the internet
    assert made == tls.read_trusted(tmp_path / tls.TRUSTED_NEW)
    assert [p.name for p in tmp_path.iterdir()] == [tls.TRUSTED_NEW]  # nothing else is left, no key of the authority
    text = (tmp_path / tls.TRUSTED_NEW).read_text()
    assert text.count("PRIVATE KEY-----") == 2  # one key, of the Pi
    if os.name == "posix":
        assert (tmp_path / tls.TRUSTED_NEW).stat().st_mode & 0o777 == 0o600
    # A browser that trusts the authority takes the Pi without a question, by each of its names, and no other name.
    client = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(made.authority))
    server = tls.context(tmp_path / tls.TRUSTED_NEW)

    def meet(name):
        a, b, c, d = (ssl.MemoryBIO() for _ in range(4))
        ours, theirs = client.wrap_bio(a, b, server_hostname=name), server.wrap_bio(c, d, server_side=True)
        for _ in range(4):
            for side in (ours, theirs):
                try:
                    side.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                c.write(b.read())
                a.write(d.read())
        return ours.getpeercert()

    for name in made.names:
        assert meet(name)
    with pytest.raises(ssl.SSLCertVerificationError):
        meet("www.example.com")


@needs_openssl
@pytest.mark.parametrize("ips", [["192.168.1.50"], []])
@pytest.mark.parametrize("name", ["DNS:www.example.com", "DNS:piscu-lan.example.com", "IP:192.168.1.51", "IP:8.8.8.8"])
def test_the_authority_can_only_speak_for_this_pi(tmp_path, named, monkeypatch, name, ips):
    """Even with its key, which is normally gone: keep it here, and sign another name with it."""
    monkeypatch.setattr(tls, "addresses", lambda: ips)
    run, kept = subprocess.run, {}

    def spy(argv, **more):
        done = run(argv, **more)
        if "ca.key" in argv and "-CA" not in argv:
            kept["pass"] = more["env"]["PISCU_PASS"]
            for file in ("ca.key", "ca.crt"):
                shutil.copy(os.path.join(more["cwd"], file), tmp_path)
        return done

    monkeypatch.setattr(subprocess, "run", spy)
    tls.make_trusted(tmp_path)
    monkeypatch.undo()
    assert "ENCRYPTED" in (tmp_path / "ca.key").read_text()
    (tmp_path / "conf").write_text("[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN=x\n[e]\nbasicConstraints=critical,CA:FALSE\n"
                                   f"authorityKeyIdentifier=keyid\nsubjectAltName={name}\n")
    done = openssl("req", "-x509", "-config", "conf", "-extensions", "e", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                   "-CA", "ca.crt", "-CAkey", "ca.key", "-passin", "pass:" + kept["pass"], "-keyout", "x.key", "-out", "x.crt", cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    done = openssl("verify", "-CAfile", "ca.crt", "x.crt", cwd=tmp_path)
    assert done.returncode != 0 and ("permitted subtree" in done.stderr or "excluded subtree" in done.stderr)


@needs_openssl
def test_making_installing_and_using_it(tmp_path, named, monkeypatch):
    path = tmp_path / "piscu-lan.toml"
    path.write_text("")
    http_port, https_port = free_tcp_port(), free_tcp_port()
    set_clock = [False]
    monkeypatch.setattr("piscu_lan.web.app.clock.is_set", lambda: set_clock[0])

    def new_app():
        app = WebApp(path, build, probe=lambda: {})
        app.config = parse({"web": {"bind": "127.0.0.1", "port": http_port, "https_port": https_port}})
        return app

    async def seen():
        client = ssl.create_default_context()
        client.check_hostname, client.verify_mode = False, ssl.CERT_NONE
        _, w = await asyncio.open_connection("127.0.0.1", https_port, ssl=client)
        der = w.get_extra_info("ssl_object").getpeercert(True)
        w.close()
        return der

    def ask(do):
        return Request("POST", "/api/certificate", {"content-type": "application/json"}, json.dumps({"do": do}).encode())

    async def main():
        app = new_app()
        await app.start()
        try:
            ordinary, before = await seen(), app.fingerprint
            for do, status in (("make", 409), ("use", 409), ("other", 400)):  # the clock is not set; nothing made
                with pytest.raises(HttpError) as error:
                    await app.set_certificate(ask(do))
                assert error.value.status == status
            with pytest.raises(HttpError):
                await app.certificate_file(Request("GET", "/piscu-lan.crt", {}))
            set_clock[0] = True
            state = json.loads((await app.set_certificate(ask("make"))).body)
            assert state["used"] is None and state["new"]["names"][1] == "piscu-lan.local"
            assert abs(state["new"]["made"] - time.time()) < 60
            assert await seen() == ordinary  # not before the user says so
            file = await app.certificate_file(Request("GET", "/piscu-lan.crt", {}))
            assert file.body == tls.read_trusted(tmp_path / tls.TRUSTED_NEW).authority and b"PRIVATE" not in file.body
            state = json.loads((await app.set_certificate(ask("use"))).body)
            assert state["new"] is None and state["used"]
            trusted = await seen()
            assert trusted != ordinary and app.fingerprint != before
        finally:
            await app.stop()
        app = new_app()  # kept after a restart
        await app.start()
        try:
            assert await seen() == trusted
        finally:
            await app.stop()
        (tmp_path / tls.TRUSTED).write_text("damaged")  # the ordinary one is still there
        app = new_app()
        await app.start()
        try:
            assert await seen() == ordinary and app.fingerprint == before
        finally:
            await app.stop()

    asyncio.run(main())


def test_the_certificate_needs_a_login():
    for route in (("GET", "/api/certificate"), ("POST", "/api/certificate"), ("GET", "/piscu-lan.crt")):
        assert WebApp.ROUTES[route][1] is False


def test_the_login_cookie_is_secure_over_https(tmp_path):
    (tmp_path / "piscu-lan.toml").write_text("")
    app = WebApp(tmp_path / "piscu-lan.toml", build, probe=lambda: {})
    assert "; Secure" in app._log_in("op", secure=True).headers["Set-Cookie"]
    assert "; Secure" not in app._log_in("op").headers["Set-Cookie"]
