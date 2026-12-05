"""Optional POST /v1/s1/decide: pinned-TLS pass-through to the loopback pot workload (fake upstream on 127.0.0.1).

Synthetic fixtures only; nothing leaves 127.0.0.0/8."""
import http.client
import json
import logging
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent import server

HOTKEY = '5' * 48
WORKLOAD = {'serving_image': 'registry/test@sha256:' + 'a' * 64, 'agent_version': '1', 'runbook_version': '1'}
AUTH = {'X-Bittensor-Version': '1', 'X-Bittensor-Hotkey': 'validator-hk', 'X-Bittensor-Receiver': HOTKEY,
        'X-Bittensor-Nonce': 'secret-nonce-123', 'X-Bittensor-Crypto': 'sr25519', 'X-Bittensor-Signature': '0xsig'}


class Upstream:
    """Fake workload. `behaviour` decides the answer; every request is recorded."""

    def __init__(self):
        self.seen = []
        self.behaviour = self.ok
        self.release = threading.Event()
        up = self

        class H(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                up.seen.append((self.path, [(k, v) for k, v in self.headers.items()], body))
                up.behaviour(self, body)

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @staticmethod
    def send(h, status, body, headers=()):
        h.send_response(status)
        for k, v in headers:
            h.send_header(k, v)
        h.send_header('Content-Length', str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def ok(self, h, body):
        self.send(h, 200, b'{"echo":' + body + b'}', [
            ('Content-Type', 'application/json'), ('X-Bittensor-Signature', '0xresp'), ('X-Bittensor-Hotkey', HOTKEY),
            ('X-Bittensor-Nonce', 'rn'), ('Set-Cookie', 'a=b'), ('X-Internal', 'leak'), ('Server', 'workload/9')])

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def upstream():
    up = Upstream()
    yield up
    up.close()


def make_service(upstream_port, timeout=5, concurrency=4):
    context, digest = server.tls_context('/dev/shm')
    agent = server.Agent(digest, WORKLOAD, b'', HOTKEY)
    calls = []
    agent.bundle = lambda nonce, hotkey: calls.append((nonce, hotkey)) or {'ok': True}
    httpd = server.AttestationServer(('127.0.0.1', 0), server.Handler)
    httpd.agent, httpd.context, httpd.allowed = agent, context, None
    httpd.pot = server.PotProxy('127.0.0.1', upstream_port, timeout=timeout, concurrency=concurrency)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread, calls


@pytest.fixture
def service(upstream):
    httpd, thread, calls = make_service(upstream.httpd.server_port)
    yield httpd, calls
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def call(httpd, method='POST', path='/v1/s1/decide', body=b'{"request_id":"r1"}', headers=None, source='127.0.0.1',
         timeout=10):
    conn = http.client.HTTPSConnection('127.0.0.1', httpd.server_port, timeout=timeout,
                                       context=ssl._create_unverified_context(), source_address=(source, 0))
    try:
        hdrs = dict(AUTH) if headers is None else headers
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read()
    finally:
        conn.close()


def raw_call(httpd, request_bytes):
    ctx = ssl._create_unverified_context()
    with socket.create_connection(('127.0.0.1', httpd.server_port), timeout=5) as s:
        with ctx.wrap_socket(s, server_hostname='x') as t:
            t.sendall(request_bytes)
            data = b''
            while True:
                chunk = t.recv(65536)
                if not chunk:
                    break
                data += chunk
    return int(data.split(b' ', 2)[1]), data


def test_pass_through_status_body_and_auth_headers(service, upstream):
    httpd, calls = service
    status, headers, body = call(httpd)
    assert status == 200
    assert json.loads(body) == {'echo': {'request_id': 'r1'}}
    names = {k for k, _ in headers}
    assert {'Content-Type', 'X-Bittensor-Signature', 'X-Bittensor-Hotkey', 'X-Bittensor-Nonce'} <= names
    assert not names & {'Set-Cookie', 'X-Internal'}
    assert dict(headers)['X-Bittensor-Signature'] == '0xresp'
    assert dict(headers).get('Server', '').startswith('BaseHTTP')   # the agent's own, not the workload's
    path, seen_headers, seen_body = upstream.seen[0]
    assert path == '/v1/s1/decide' and seen_body == b'{"request_id":"r1"}'
    seen = dict(seen_headers)
    for k, v in AUTH.items():
        assert seen[k] == v
    assert not calls   # /attest machinery untouched


def test_upstream_status_is_passed_through(service, upstream):
    httpd, _ = service
    upstream.behaviour = lambda h, b: Upstream.send(h, 401, b'{"error":"auth"}', [('Content-Type', 'application/json')])
    status, _, body = call(httpd)
    assert (status, body) == (401, b'{"error":"auth"}')


def test_header_allowlist_drops_everything_else(service, upstream):
    httpd, _ = service
    hdrs = dict(AUTH, **{'Cookie': 'c=1', 'Authorization': 'Bearer x', 'X-Forwarded-For': '6.6.6.6',
                         'Connection': 'keep-alive, X-Bittensor-Nonce', 'Keep-Alive': '5', 'TE': 'trailers',
                         'Upgrade': 'h2c', 'Proxy-Authorization': 'x', 'X-Real-IP': '1.2.3.4',
                         'Content-Type': 'text/plain', 'Via': '1.1 evil'})
    assert call(httpd, headers=hdrs)[0] == 200
    names = {k.lower() for k, _ in upstream.seen[0][1]}
    allowed = {h.lower() for h in server.POT_AUTH_HEADERS} | {'content-type', 'content-length', 'host', 'accept-encoding'}
    assert names <= allowed
    assert dict(upstream.seen[0][1])['Content-Type'] == 'application/json'
    assert dict(upstream.seen[0][1])['Host'].startswith('127.0.0.1:')


def test_duplicate_auth_header_refused(service, upstream):
    httpd, _ = service
    req = (b'POST /v1/s1/decide HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nX-Bittensor-Hotkey: a\r\n'
           b'X-Bittensor-Hotkey: b\r\n\r\n{}')
    assert raw_call(httpd, req)[0] == 400
    assert not upstream.seen


def test_request_size_limits(service, upstream):
    httpd, _ = service
    assert call(httpd, body=b'x' * server.POT_MAX_REQUEST)[0] == 200
    upstream.seen.clear()
    big = b'POST /v1/s1/decide HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n' % (server.POT_MAX_REQUEST + 1)
    assert raw_call(httpd, big)[0] == 413
    chunked = b'POST /v1/s1/decide HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n'
    assert raw_call(httpd, chunked)[0] == 400
    nolen = b'POST /v1/s1/decide HTTP/1.1\r\nHost: x\r\n\r\n'
    assert raw_call(httpd, nolen)[0] == 400
    assert not upstream.seen


def test_response_size_limit_with_and_without_length(service, upstream):
    httpd, _ = service
    upstream.behaviour = lambda h, b: Upstream.send(h, 200, b'x' * server.POT_MAX_RESPONSE, [('Content-Type', 'a/b')])
    status, _, body = call(httpd)
    assert status == 200 and len(body) == server.POT_MAX_RESPONSE
    upstream.behaviour = lambda h, b: Upstream.send(h, 200, b'x' * (server.POT_MAX_RESPONSE + 1))
    assert call(httpd)[0] == 502

    def chunked(h, b):   # no Content-Length: the limit must hold while streaming
        h.send_response(200)
        h.send_header('Transfer-Encoding', 'chunked')
        h.end_headers()
        piece = b'y' * 65536
        try:
            for _ in range(20):
                h.wfile.write(b'%x\r\n%s\r\n' % (len(piece), piece))
            h.wfile.write(b'0\r\n\r\n')
        except OSError:
            pass
    upstream.behaviour = chunked
    assert call(httpd)[0] == 502


def test_upstream_down_is_503(upstream):
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()   # nothing listens there now
    httpd, thread, _ = make_service(port)
    try:
        status, _, body = call(httpd)
        assert (status, json.loads(body)) == (503, {'error': 'upstream unavailable'})
        assert call(httpd, method='GET', path='/healthz')[0] == 200   # agent itself stays up
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_upstream_timeout_is_504(upstream):
    upstream.behaviour = lambda h, b: upstream.release.wait(5)
    httpd, thread, _ = make_service(upstream.httpd.server_port, timeout=0.5)
    try:
        t0 = time.monotonic()
        assert call(httpd)[0] == 504
        assert time.monotonic() - t0 < 3
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


@pytest.mark.parametrize('connection_close', [False, True])
def test_upstream_trickle_hits_total_deadline(upstream, connection_close):
    def trickle(h, b):
        h.send_response(200)
        if connection_close:
            h.send_header('Connection', 'close')
        h.send_header('Content-Length', '100')
        h.end_headers()
        try:
            for _ in range(100):
                h.wfile.write(b'x')
                h.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass
    upstream.behaviour = trickle
    httpd, thread, _ = make_service(upstream.httpd.server_port, timeout=1)
    try:
        t0 = time.monotonic()
        assert call(httpd)[0] == 504
        assert time.monotonic() - t0 < 4
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_concurrency_cap(upstream):
    entered = threading.Event()

    def slow(h, b):
        entered.set()
        upstream.release.wait(5)
        Upstream.send(h, 200, b'{}')
    upstream.behaviour = slow
    httpd, thread, _ = make_service(upstream.httpd.server_port, concurrency=1)
    try:
        first = {}
        t = threading.Thread(target=lambda: first.update(r=call(httpd)))
        t.start()
        assert entered.wait(5)
        assert call(httpd)[0:1] == (503,)
        upstream.release.set()
        t.join(5)
        assert first['r'][0] == 200
        upstream.release.clear()
        upstream.behaviour = upstream.ok
        assert call(httpd)[0] == 200   # slot released
    finally:
        upstream.release.set()
        httpd.shutdown()
        httpd.server_close()
        thread.join()


@pytest.mark.parametrize('value', [
    'http://10.0.0.1:8091', 'http://192.168.1.2:8091', 'http://1.1.1.1:80', 'http://localhost:8091',
    'http://evil.example:8091', 'https://127.0.0.1:8091', 'http://127.0.0.1', 'http://127.0.0.1:0',
    'http://127.0.0.1:8091/x', 'http://u:p@127.0.0.1:8091', 'http://127.0.0.1:8091?a=1', 'http://[::ffff:10.0.0.1]:1',
    'http://0.0.0.0:8091', 'http://127.0.0.1:99999', '', 'http://127.0.0.1:8091 ', 'unix:/run/x'])
def test_non_loopback_or_malformed_upstream_refused(value):
    with pytest.raises(ValueError, match='SN92_POT_UPSTREAM'):
        server.pot_upstream(value)


def test_unset_means_disabled_and_set_is_read_from_env(monkeypatch):
    monkeypatch.delenv('SN92_POT_UPSTREAM', raising=False)
    assert server.pot_upstream() is None   # opt-in: no default upstream
    monkeypatch.setenv('SN92_POT_UPSTREAM', 'http://127.0.0.1:8091')
    assert server.pot_upstream() == ('127.0.0.1', 8091)
    monkeypatch.setenv('SN92_POT_UPSTREAM', '')
    with pytest.raises(ValueError, match='SN92_POT_UPSTREAM'):
        server.pot_upstream()   # set-but-empty is a typo, not "off"


def test_loopback_upstreams_accepted():
    assert server.pot_upstream('http://[::1]:9000') == ('::1', 9000)
    assert server.pot_upstream('http://127.0.0.2:9000/') == ('127.0.0.2', 9000)
    with pytest.raises(ValueError):
        server.PotProxy('10.0.0.1', 1)


def test_main_refuses_non_loopback_upstream(monkeypatch):
    monkeypatch.setenv('SN92_MINER_HOTKEY', HOTKEY)
    monkeypatch.delenv('SN92_VALIDATOR_ALLOW', raising=False)
    monkeypatch.setenv('SN92_POT_UPSTREAM', 'http://203.0.113.7:8091')
    with pytest.raises(ValueError, match='SN92_POT_UPSTREAM'):
        server.main()
    monkeypatch.setenv('SN92_POT_UPSTREAM', '')
    with pytest.raises(ValueError, match='SN92_POT_UPSTREAM'):
        server.main()


def test_attest_unchanged_and_allowlist_only_on_attest_and_healthz(service, upstream):
    httpd, calls = service
    ok = json.dumps({'hotkey': HOTKEY, 'nonce': 'ab' * 32}).encode()
    status, _, body = call(httpd, path='/attest', body=ok, headers={})
    assert (status, json.loads(body)) == (200, {'ok': True})
    assert call(httpd, path='/attest', body=ok, headers={})[0] == 429   # per-source limit still applies
    httpd.allowed = (server.ipaddress.ip_network('127.0.0.2/32'),)
    assert call(httpd, path='/attest', body=b'not json', headers={}, source='127.0.0.3')[0:1] == (403,)
    status, _, body = call(httpd, method='GET', path='/healthz', headers={}, source='127.0.0.3')
    assert (status, json.loads(body)) == (403, {'error': 'forbidden'})
    status, _, body = call(httpd, method='GET', path='/healthz', headers={}, source='127.0.0.2')
    assert (status, json.loads(body)) == (200, {'ok': True, 'scoring_transport': 's1-decide-v1'})
    assert not upstream.seen
    assert call(httpd, source='127.0.0.3')[0] == 200   # /v1/s1/decide is not IP-filtered
    assert call(httpd, method='GET', path='/v1/s1/decide', headers={}, source='127.0.0.2')[0] == 404
    assert call(httpd, path='/other', source='127.0.0.2')[0] == 404
    assert len(calls) == 1


def test_never_logs_bodies_headers_ips_or_nonces(service, upstream, caplog):
    httpd, _ = service
    caplog.set_level(logging.DEBUG)
    call(httpd, body=b'{"secret_body":"BODY-SECRET"}')
    upstream.close()
    call(httpd, body=b'{"secret_body":"BODY-SECRET"}')
    text = caplog.text
    assert 'pot upstream unavailable' in text   # capture works
    for needle in ('BODY-SECRET', 'secret-nonce-123', '0xsig', '127.0.0.1', 'validator-hk'):
        assert needle not in text


def make_disabled_service():
    """The 0.2.4 shape: no pot proxy configured."""
    context, digest = server.tls_context('/dev/shm')
    agent = server.Agent(digest, WORKLOAD, b'', HOTKEY)
    calls = []
    agent.bundle = lambda nonce, hotkey: calls.append((nonce, hotkey)) or {'ok': True}
    httpd = server.AttestationServer(('127.0.0.1', 0), server.Handler)
    httpd.agent, httpd.context, httpd.allowed = agent, context, None
    assert httpd.pot is None
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread, calls


def test_disabled_by_default_is_attestation_only(upstream):
    httpd, thread, calls = make_disabled_service()
    try:
        status, _, body = call(httpd)   # a signed pot request
        assert (status, json.loads(body)) == (404, {'error': 'not found'})
        assert not upstream.seen
        ok = json.dumps({'hotkey': HOTKEY, 'nonce': 'ab' * 32}).encode()
        status, _, body = call(httpd, path='/attest', body=ok, headers={})
        assert (status, json.loads(body)) == (200, {'ok': True})
        status, _, body = call(httpd, method='GET', path='/healthz', headers={})
        assert (status, body) == (200, b'{"ok":true}')
        # the 0.2.4 allowlist behaviour is unchanged: refused at connection level, every path
        httpd.allowed = (server.ipaddress.ip_network('127.0.0.2/32'),)
        for path in ('/attest', '/v1/s1/decide', '/other'):
            assert call(httpd, path=path, source='127.0.0.3')[0] == 403
        assert call(httpd, method='GET', path='/healthz', headers={}, source='127.0.0.3')[0] == 403
        assert call(httpd, path='/v1/s1/decide', source='127.0.0.2')[0] == 404
        assert len(calls) == 1
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_connection_deadline_is_extended_only_for_pot_requests(upstream, monkeypatch):
    monkeypatch.setattr(server, 'REQUEST_DEADLINE', 1)
    monkeypatch.setattr(server, 'POT_DEADLINE', 6)
    upstream.behaviour = lambda h, b: (time.sleep(2), Upstream.send(h, 200, b'{"late":true}'))
    httpd, thread, _ = make_service(upstream.httpd.server_port, timeout=5)
    try:
        assert call(httpd)[0::2] == (200, b'{"late":true}')   # outlives the 1 s base deadline
        monkeypatch.setattr(server, 'POT_DEADLINE', 1)          # extension no longer long enough
        with pytest.raises((OSError, http.client.HTTPException)):
            call(httpd)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()
