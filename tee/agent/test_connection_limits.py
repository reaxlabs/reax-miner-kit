"""Connection admission and absolute pre-request deadlines over real loopback TLS, pot proxy enabled.

Adapted from the TEE Build agent test suite (source e1f07da1be109d623078473970e8b9ee7e30f831). The limiter and the
header deadline are active only when the optional pot proxy is on; the attestation-only behaviour of 0.2.4 is covered at
the end of this file. Synthetic fixtures only; nothing leaves 127.0.0.0/8."""
import http.client
import ipaddress
import json
import logging
import socket
import ssl
import threading
import time
from contextlib import ExitStack

import pytest

from agent import server
from agent.test_pot_proxy import AUTH, Upstream

ENABLED_HEALTH = (200, {'ok': True, 'scoring_transport': 's1-decide-v1'})


def eventually(predicate, timeout=3):
    end = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < end, 'condition did not become true'
        time.sleep(.005)


@pytest.fixture
def services():
    context, _ = server.tls_context('/dev/shm')
    with ExitStack() as stack:
        def start(limits=None, allowed=('127.0.0.2/32',), header_timeout=2, pot=9):
            httpd = server.AttestationServer(
                ('127.0.0.1', 0), server.Handler, connection_limits=limits,
                header_timeout=header_timeout)
            httpd.context = context
            # Port 9 (discard) is not contacted unless a test passes a fake upstream port; pot=None means proxy off.
            httpd.pot = server.PotProxy('127.0.0.1', pot) if pot else None
            httpd.allowed = tuple(ipaddress.ip_network(net) for net in allowed) if allowed is not None else None
            thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': .005}, daemon=True)
            thread.start()

            def close():
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2)
                eventually(lambda: httpd.connection_limits.active == 0)
            stack.callback(close)
            return httpd
        yield start


def connect(httpd, source='127.0.0.1', tls=False):
    sock = socket.create_connection(httpd.server_address, timeout=2, source_address=(source, 0))
    if tls:
        try:
            return ssl._create_unverified_context().wrap_socket(sock, server_hostname='agent')
        except BaseException:
            sock.close()
            raise
    return sock


def health(httpd, source='127.0.0.2'):
    conn = http.client.HTTPSConnection(*httpd.server_address, timeout=2,
                                      context=ssl._create_unverified_context(), source_address=(source, 0))
    try:
        conn.request('GET', '/healthz')
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def assert_closed(sock):
    try:
        assert sock.recv(1024) == b''
    except (ConnectionResetError, ssl.SSLError):
        pass


def test_listen_queue_can_hold_the_default_connection_budget(monkeypatch):
    monkeypatch.delenv('SN92_MAX_CONN', raising=False)
    with server.AttestationServer(('127.0.0.1', 0), server.Handler) as httpd, ExitStack() as clients:
        # Leave the server idle so every connection has to fit in the kernel queue.
        for _ in range(httpd.connection_limits.max_conn):
            clients.enter_context(socket.create_connection(httpd.server_address, timeout=.2))
        assert httpd.connection_limits.active == 0


@pytest.mark.parametrize('tls', [False, True])
def test_public_flood_preserves_validator_slots(services, monkeypatch, caplog, tls):
    limits = server.ConnectionLimits(max_conn=6, reserved_conn=2, per_ip=16)
    httpd = services(limits)
    spawned = []
    original = httpd.process_request_thread

    def track(*args):
        spawned.append(1)
        original(*args)
    monkeypatch.setattr(httpd, 'process_request_thread', track)
    caplog.set_level(logging.INFO, logger=server.LOG.name)
    with ExitStack() as clients:
        for _ in range(4):
            clients.enter_context(connect(httpd, tls=tls))
        eventually(lambda: limits.active == 4)
        eventually(lambda: len(spawned) == 4)
        for _ in range(20):
            with connect(httpd) as rejected:
                assert_closed(rejected)
        assert limits.rejected == {'total': 0, 'reserved': 20, 'source': 0}
        assert len(spawned) == 4  # excess sockets never reach a handler thread
        assert health(httpd) == ENABLED_HEALTH
        assert len(spawned) == 5
    eventually(lambda: limits.active == 0)
    assert not limits._sources
    assert not caplog.records  # neither source addresses nor per-source counters are logged


def test_global_cap_includes_allowlisted_connections(services):
    limits = server.ConnectionLimits(max_conn=3, reserved_conn=1, per_ip=1)
    httpd = services(limits)
    with ExitStack() as clients:
        for _ in range(3):
            clients.enter_context(connect(httpd, source='127.0.0.2'))
        eventually(lambda: limits.active == 3)
        with connect(httpd, source='127.0.0.2') as rejected:
            assert_closed(rejected)
        assert limits.rejected['total'] == 1
        assert limits.rejected['source'] == 0  # trusted source is exempt, but still globally capped


@pytest.mark.parametrize('allowed', [None, ()])
def test_no_allowlist_means_no_reserved_slots(services, allowed):
    limits = server.ConnectionLimits(max_conn=3, reserved_conn=2, per_ip=4)
    httpd = services(limits, allowed=allowed)
    with ExitStack() as clients:
        for _ in range(3):
            clients.enter_context(connect(httpd))
        eventually(lambda: limits.active == 3)
        assert limits.rejected == {'total': 0, 'reserved': 0, 'source': 0}
        with connect(httpd) as rejected:
            assert_closed(rejected)
        assert limits.rejected['total'] == 1


def test_per_source_cap_and_close_release(services):
    limits = server.ConnectionLimits(max_conn=6, reserved_conn=1, per_ip=2)
    httpd = services(limits)
    with ExitStack() as clients:
        first = clients.enter_context(connect(httpd))
        clients.enter_context(connect(httpd))
        eventually(lambda: limits.active == 2)
        with connect(httpd) as rejected:
            assert_closed(rejected)
        assert limits.rejected['source'] == 1
        clients.enter_context(connect(httpd, source='127.0.0.3'))
        eventually(lambda: limits.active == 3)
        first.close()
        eventually(lambda: limits.active == 2)
        clients.enter_context(connect(httpd))
        eventually(lambda: limits.active == 3)


def test_limits_shared_across_listeners(services):
    limits = server.ConnectionLimits(max_conn=3, reserved_conn=1, per_ip=2)
    first, second = services(limits), services(limits)
    with connect(first), connect(second):
        eventually(lambda: limits.active == 2)
        with connect(second) as rejected:
            assert_closed(rejected)
        assert limits.rejected['reserved'] == 1
        assert health(second)[0] == 200
        assert health(first)[0] == 200


@pytest.mark.parametrize('stage', ['handshake', 'request_line', 'headers', 'combined'])
def test_absolute_handshake_and_header_deadline_releases_slot(services, stage):
    limits = server.ConnectionLimits(max_conn=2, reserved_conn=1, per_ip=1)
    timeout = .5
    httpd = services(limits, header_timeout=timeout)
    start = time.monotonic()
    with connect(httpd) as raw:
        eventually(lambda: limits.active == 1)
        if stage == 'combined':
            # TLS and headers share a budget; completing TLS does not restart it.
            time.sleep(timeout * .5)
        sock = raw if stage == 'handshake' else ssl._create_unverified_context().wrap_socket(raw, server_hostname='x')
        with sock:
            if stage in ('headers', 'combined'):
                sock.sendall(b'GET /healthz HTTP/1.1\r\nHost: x\r\nX-Slow: ')
            elif stage == 'request_line':
                sock.sendall(b'GET /hea')
            eventually(lambda: limits.active == 0)
            elapsed = time.monotonic() - start
            assert timeout * .8 <= elapsed < timeout * 1.7
            assert_closed(sock)
        assert limits._public == 0 and not limits._sources
        assert health(httpd)[0] == 200


def test_dripping_headers_cannot_reset_deadline(services):
    limits = server.ConnectionLimits(max_conn=2, reserved_conn=1, per_ip=1)
    httpd = services(limits, header_timeout=.35)
    with connect(httpd, tls=True) as sock:
        sock.sendall(b'GET /healthz HTTP/1.1\r\nHost: x\r\nX-Slow: ')
        start = time.monotonic()
        while limits.active:
            try:
                sock.sendall(b'x')
            except OSError:
                break
            time.sleep(.025)
            assert time.monotonic() - start < 1
        eventually(lambda: limits.active == 0)
        assert .25 <= time.monotonic() - start < .7
        assert_closed(sock)


def test_complete_headers_restore_body_deadline(services):
    limits = server.ConnectionLimits(max_conn=2, reserved_conn=1, per_ip=1)
    httpd = services(limits, allowed=None, header_timeout=.2)
    with connect(httpd, tls=True) as sock:
        # /attest rejects this JSON before any agent/evidence access.
        sock.sendall(b'POST /attest HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n')
        time.sleep(.4)
        assert limits.active == 1
        sock.sendall(b'{}')
        assert b'400 Bad Request' in sock.recv(4096)
    eventually(lambda: limits.active == 0)


def test_delayed_watchdog_cannot_revive_expired_header_budget(services, monkeypatch):
    class DelayedTimer:
        # Model a timer thread that has not been scheduled at its deadline.
        def __init__(self, *args):
            pass
        def start(self):
            pass
        def cancel(self):
            pass
    monkeypatch.setattr(server.threading, 'Timer', DelayedTimer)
    httpd = services(header_timeout=.2, allowed=None)
    with connect(httpd, tls=True) as sock:
        sock.sendall(b'GET /healthz HTTP/1.1\r\nHost: x\r\nX-Slow: ')
        for _ in range(8):
            sock.sendall(b'x')  # every individual read stays below the socket timeout
            time.sleep(.04)
        sock.sendall(b'\r\n\r\n')
        assert_closed(sock)
    eventually(lambda: httpd.connection_limits.active == 0)


def test_thousand_open_close_cycles_do_not_leak_slots(services):
    limits = server.ConnectionLimits(max_conn=2, reserved_conn=1, per_ip=1)
    httpd = services(limits)
    for _ in range(1000):
        with connect(httpd):
            eventually(lambda: limits.active == 1)
        eventually(lambda: limits.active == 0)
    assert not limits._connections and not limits._sources and limits._public == 0
    assert limits.rejected == {'total': 0, 'reserved': 0, 'source': 0}
    assert health(httpd)[0] == 200


def test_thread_start_failure_returns_slot(services, monkeypatch):
    httpd = services(server.ConnectionLimits(max_conn=2, reserved_conn=1, per_ip=1))
    from socketserver import ThreadingMixIn
    def fail(*args):
        raise RuntimeError('thread unavailable')
    monkeypatch.setattr(ThreadingMixIn, 'process_request', fail)
    with connect(httpd) as sock:
        assert_closed(sock)
    eventually(lambda: httpd.connection_limits.active == 0)
    assert not httpd.connection_limits._sources


def test_limits_read_environment(monkeypatch):
    monkeypatch.setenv('SN92_MAX_CONN', '12')
    monkeypatch.setenv('SN92_RESERVED_CONN', '3')
    monkeypatch.setenv('SN92_MAX_CONN_PER_IP', '2')
    limits = server.ConnectionLimits()
    assert (limits.max_conn, limits.reserved_conn, limits.per_ip) == (12, 3, 2)


@pytest.mark.parametrize('config', [(0, 0, 1), (2, -1, 1), (2, 3, 1), (2, 1, 0)])
def test_invalid_limits_refused(config):
    with pytest.raises(ValueError, match='connection limits'):
        server.ConnectionLimits(*config)


def test_defaults(monkeypatch):
    for name in ('SN92_MAX_CONN', 'SN92_RESERVED_CONN', 'SN92_MAX_CONN_PER_IP'):
        monkeypatch.delenv(name, raising=False)
    limits = server.ConnectionLimits()
    assert (limits.max_conn, limits.reserved_conn, limits.per_ip) == (64, 8, 16)
    with server.AttestationServer(('127.0.0.1', 0), server.Handler) as httpd:
        assert httpd.header_timeout == 10


# --- pot proxy enabled: the public route must not bypass the budgets -------------------------------------------------

def decide(httpd, source, body=b'{"request_id":"r1"}'):
    conn = http.client.HTTPSConnection(*httpd.server_address, timeout=5,
                                      context=ssl._create_unverified_context(), source_address=(source, 0))
    try:
        conn.request('POST', '/v1/s1/decide', body=body, headers=dict(AUTH))
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def test_public_decide_is_limited_per_source_before_tls_or_thread(services, monkeypatch, caplog):
    up = Upstream()
    try:
        limits = server.ConnectionLimits(max_conn=8, reserved_conn=2, per_ip=2)
        httpd = services(limits, pot=up.httpd.server_port)
        spawned = []
        original = httpd.process_request_thread

        def track(*args):
            spawned.append(1)
            original(*args)
        monkeypatch.setattr(httpd, 'process_request_thread', track)
        caplog.set_level(logging.INFO, logger=server.LOG.name)
        assert decide(httpd, '127.0.0.5')[0] == 200  # untrusted validator within budget is served
        with ExitStack() as clients:
            for _ in range(2):
                clients.enter_context(connect(httpd, source='127.0.0.5'))
            eventually(lambda: limits.active == 2 and len(spawned) == 3)
            for _ in range(10):
                with connect(httpd, source='127.0.0.5') as rejected:
                    assert_closed(rejected)
            assert limits.rejected == {'total': 0, 'reserved': 0, 'source': 10}
            assert len(spawned) == 3  # no thread and no TLS work for the refused sockets
            assert decide(httpd, '127.0.0.6')[0] == 200  # another source is unaffected
        assert len(up.seen) == 2
        eventually(lambda: limits.active == 0)
        assert not caplog.records
    finally:
        up.close()


def test_public_decide_flood_cannot_take_validator_reserve(services):
    up = Upstream()
    try:
        limits = server.ConnectionLimits(max_conn=6, reserved_conn=2, per_ip=16)
        httpd = services(limits, pot=up.httpd.server_port)
        with ExitStack() as clients:
            for i in range(4):
                clients.enter_context(connect(httpd, source=f'127.0.0.{10 + i}'))
            eventually(lambda: limits.active == 4)
            with connect(httpd, source='127.0.0.20') as rejected:
                assert_closed(rejected)
            assert limits.rejected['reserved'] == 1
            assert health(httpd) == ENABLED_HEALTH  # allowlisted validator still gets in
        assert limits.rejected == {'total': 0, 'reserved': 1, 'source': 0}
    finally:
        up.close()


def test_untrusted_source_still_refused_on_attestation_routes(services):
    httpd = services(server.ConnectionLimits(max_conn=4, reserved_conn=1, per_ip=2))
    assert health(httpd, source='127.0.0.2') == ENABLED_HEALTH
    assert health(httpd, source='127.0.0.9') == (403, {'error': 'forbidden'})


# --- pot proxy disabled: 0.2.4 attestation-only behaviour is unchanged ------------------------------------------------

def test_proxy_off_has_no_admission_control(services):
    limits = server.ConnectionLimits(max_conn=1, reserved_conn=0, per_ip=1)
    httpd = services(limits, pot=None)
    with ExitStack() as clients:
        for _ in range(4):
            clients.enter_context(connect(httpd, source='127.0.0.9', tls=True))
        assert health(httpd) == (200, {'ok': True})
    assert limits.rejected == {'total': 0, 'reserved': 0, 'source': 0} and limits.active == 0


def test_proxy_off_keeps_legacy_connection_level_403(services):
    httpd = services(pot=None)
    with connect(httpd, source='127.0.0.9', tls=True) as sock:  # TLS completes first, as in 0.2.4
        data = sock.recv(4096)
        assert data.startswith(b'HTTP/1.1 403 Forbidden') and data.endswith(b'{"error":"forbidden"}')
    assert health(httpd) == (200, {'ok': True})


def test_proxy_off_ignores_header_budget_and_limit_environment(services, monkeypatch):
    for name in ('SN92_MAX_CONN', 'SN92_RESERVED_CONN', 'SN92_MAX_CONN_PER_IP'):
        monkeypatch.setenv(name, 'not-a-number')  # never read while the proxy is off
    httpd = services(header_timeout=.2, pot=None)
    with connect(httpd, source='127.0.0.2', tls=True) as sock:
        sock.sendall(b'GET /healthz HTTP/1.1\r\nHost: x\r\n')
        time.sleep(.6)  # a pot-enabled agent would have closed this at header_timeout
        sock.sendall(b'\r\n')
        assert b'200 OK' in sock.recv(4096)


def test_proxy_off_deadline_constants_unchanged():
    assert server.REQUEST_DEADLINE == 30 and server.POT_DEADLINE == 45


def _stub_main(monkeypatch, created):
    class Stop(Exception):
        pass

    class Fake:
        def __init__(self, address, handler, connection_limits=None):
            created.append(connection_limits)

        def serve_forever(self):
            raise Stop

        def server_close(self):
            pass
    monkeypatch.setattr(server, 'AttestationServer', Fake)
    monkeypatch.setattr(server, 'miner_hotkey', lambda: '5' * 48)
    monkeypatch.setattr(server, 'validator_allow', lambda: None)
    monkeypatch.setattr(server, 'tls_context', lambda tmp: (None, b'\0' * 32))
    monkeypatch.setattr(server, 'Agent', lambda *a: None)
    monkeypatch.setattr(server, 'workload_file', lambda path: {})
    monkeypatch.setattr(server, 'wg_key', lambda: b'')
    return Stop


def test_main_builds_limiter_only_with_proxy(monkeypatch):
    created = []
    stop = _stub_main(monkeypatch, created)
    monkeypatch.setenv('SN92_LISTEN_HOST', '127.0.0.1')
    monkeypatch.delenv('SN92_POT_UPSTREAM', raising=False)
    monkeypatch.setenv('SN92_MAX_CONN', 'garbage')
    with pytest.raises(stop):
        server.main()
    assert created == [None]  # proxy off: no limiter, limit variables not read
    created.clear()
    monkeypatch.setenv('SN92_POT_UPSTREAM', 'http://127.0.0.1:8091')
    with pytest.raises(ValueError):
        server.main()  # invalid limits refuse to start rather than silently leave the public route unbounded
    monkeypatch.setenv('SN92_MAX_CONN', '5')
    monkeypatch.setenv('SN92_RESERVED_CONN', '1')
    with pytest.raises(stop):
        server.main()
    assert isinstance(created[0], server.ConnectionLimits) and created[0].max_conn == 5
