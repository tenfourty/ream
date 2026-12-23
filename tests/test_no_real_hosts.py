"""The suite's network guard (`_refuse_real_hosts` in conftest.py): a test that tries to
reach anything but this machine is refused before a byte leaves, and fails. Only reserved
names and addresses here (RFC 2606, RFC 5737), never a real host."""

import http.client
import http.server
import socket
import threading
import urllib.request

import conftest
import httpx
import pytest


@pytest.fixture()
def refused(real_hosts_refused):
    """What the guard refused in this test, forgotten afterwards: these refusals are meant."""
    yield real_hosts_refused
    real_hosts_refused.clear()


@pytest.fixture()
def server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def _urllib(host, port):
    with urllib.request.urlopen(f"http://{host}:{port}/", timeout=5) as answer:
        return answer.read()


def _http_client(host, port):
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", "/")
        return conn.getresponse().read()
    finally:
        conn.close()


def _httpx(host, port):
    return httpx.get(f"http://{host}:{port}/", timeout=5, trust_env=False).content


CLIENTS = pytest.mark.parametrize("get", [_urllib, _http_client, _httpx])


@CLIENTS
@pytest.mark.parametrize("host", ["example.invalid", "192.0.2.1"])
def test_a_real_host_is_refused_and_named(refused, get, host):
    with pytest.raises(conftest.RealHostRefused, match=host.replace(".", r"\.")):
        get(host, 80)
    assert len(refused) == 1 and host in refused[0]


@CLIENTS
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_works(real_hosts_refused, server, get, host):
    assert get(host, server) == b"ok"
    assert real_hosts_refused == []


def test_a_refused_connection_never_leaves(refused, monkeypatch):
    """Seen from the other end: a listener the guard is told is not loopback gets nothing."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.setblocking(False)
        monkeypatch.setattr(conftest, "_is_this_machine", lambda host: False)
        with pytest.raises(conftest.RealHostRefused):
            _urllib("127.0.0.1", listener.getsockname()[1])
        with pytest.raises(BlockingIOError):
            listener.accept()


def test_a_datagram_to_a_real_host_is_refused(refused):
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s,
        pytest.raises(conftest.RealHostRefused, match=r"192\.0\.2\.1"),
    ):
        s.sendto(b"x", ("192.0.2.1", 9))


def test_a_unix_socket_works(real_hosts_refused, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # a relative path: a socket's path is at most 107 bytes
    with (
        socket.socket(socket.AF_UNIX) as listener,
        socket.socket(socket.AF_UNIX) as s,
    ):
        listener.bind("s")
        listener.listen(1)
        s.connect("s")
    assert real_hosts_refused == []


def test_a_refusal_the_code_swallowed_still_fails_the_test(refused):
    """The command-line tools turn a failed call into an exit code a test may expect."""
    try:
        socket.create_connection(("192.0.2.1", 80), timeout=5)
    except Exception:  # noqa: S110, BLE001 -- the swallowing is the point
        pass
    with pytest.raises(pytest.fail.Exception, match=r"192\.0\.2\.1"):
        conftest.fail_if_refused(refused)


def test_only_the_test_databases_name_may_be_looked_up(refused, monkeypatch):
    """psycopg looks up PG_TEST_DSN's host in Python before libpq connects (CI's is a name).
    The guard is called directly, so no lookup is made."""
    monkeypatch.setenv("PG_TEST_DSN", "postgresql://u@db.example.invalid:5432/x")
    monkeypatch.setattr(conftest, "_DATABASE_HOSTS", conftest._database_hosts())
    conftest._network_guard("socket.getaddrinfo", ("db.example.invalid", 5432, 0, 0, 0))
    with pytest.raises(conftest.RealHostRefused):
        conftest._network_guard(
            "socket.getaddrinfo", ("example.invalid", 5432, 0, 0, 0)
        )
