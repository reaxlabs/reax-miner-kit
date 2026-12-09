"""HTTPS challenge service. Run only inside the target confidential VM."""
import base64
import datetime as dt
import hashlib
import http.client
import ipaddress
import json
import logging
import math
import os
import re
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.x509.oid import NameOID
from teeverify import binding, nvidia
from . import evidence

LOG = logging.getLogger("sn92-attest-agent")

def log(msg, level="info"):
    LOG.info(json.dumps({"ts": dt.datetime.now(dt.timezone.utc).isoformat(), "level": level, "app": "sn92-attest-agent", "msg": msg}, separators=(",", ":")))

def workload_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if st.st_uid != 0 or not stat.S_ISREG(st.st_mode) or st.st_mode & 0o022 or st.st_size > 4096:
            raise ValueError("workload config must be root-owned and not group/world writable")
        with os.fdopen(fd, "rb") as f:
            fd = -1
            workload = json.load(f)
        binding.workload_digest(workload)
        return workload
    finally:
        if fd != -1:
            os.close(fd)

def miner_hotkey():
    hotkey = os.environ.get('SN92_MINER_HOTKEY', '')
    if not re.fullmatch(r'[1-9A-HJ-NP-Za-km-z]{47,48}', hotkey):
        raise ValueError('SN92_MINER_HOTKEY must have SS58 shape')
    return hotkey

def validator_allow():
    value = os.environ.get('SN92_VALIDATOR_ALLOW')
    if value is None:
        return None
    if not value.strip():
        raise ValueError('SN92_VALIDATOR_ALLOW must contain CIDRs')
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in value.split(','))

# Optional pot endpoint POST /v1/s1/decide. Off unless SN92_POT_UPSTREAM is set; with it unset the agent serves
# /attest and /healthz exactly as before.
REQUEST_DEADLINE = 30      # absolute per-connection deadline after the TLS handshake (unchanged from 0.2.4)
POT_PATH = '/v1/s1/decide'
POT_UPSTREAM_ENV = 'SN92_POT_UPSTREAM'
POT_MAX_REQUEST = 256 * 1024
POT_MAX_RESPONSE = 1024 * 1024
POT_UPSTREAM_TIMEOUT = 30
POT_DEADLINE = 45          # absolute per-connection deadline once a /v1/s1/decide request is being served
POT_MAX_CONCURRENCY = 8
# btauth/1 (bittensor.http_auth) headers. Everything else from the client (Host, Cookie, X-Forwarded-*, hop-by-hop,
# Transfer-Encoding, ...) is dropped; the workload verifies the signature over method, path, body and these headers.
POT_AUTH_HEADERS = ('X-Bittensor-Version', 'X-Bittensor-Hotkey', 'X-Bittensor-Receiver', 'X-Bittensor-Nonce',
                    'X-Bittensor-Crypto', 'X-Bittensor-Signature')
_AUTH_LOWER = {h.lower(): h for h in POT_AUTH_HEADERS}


def pot_upstream(value=None):
    """(host, port) of the loopback-only pot workload, or None when the proxy is not enabled.

    The proxy is opt-in: an unset SN92_POT_UPSTREAM disables it. A set but invalid value (including an empty one)
    refuses to start, so a typo cannot silently switch the endpoint off or point it somewhere else."""
    raw = os.environ.get(POT_UPSTREAM_ENV) if value is None else value
    if raw is None:
        return None
    if not raw or len(raw) > 64 or not raw.isascii() or any(c.isspace() for c in raw):
        raise ValueError('SN92_POT_UPSTREAM must be http://<loopback IP>:<port>')
    url = urlsplit(raw)
    try:
        port = url.port
        addr = ipaddress.ip_address(url.hostname or '')
    except ValueError:
        raise ValueError('SN92_POT_UPSTREAM must be http://<loopback IP>:<port>') from None
    if (url.scheme != 'http' or not addr.is_loopback or port is None or not 0 < port < 65536 or url.username
            or url.password or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('SN92_POT_UPSTREAM must be http://<loopback IP>:<port>')
    return str(addr), port


def wg_key():
    raw = os.environ.get("SN92_WG_PUBLIC_KEY")
    if raw is None:
        iface = os.environ.get("SN92_WG_INTERFACE", "wg0")
        if not re.fullmatch(r"[A-Za-z0-9_.=-]{1,15}", iface):
            raise ValueError("invalid interface")
        raw = subprocess.check_output(["wg", "show", iface, "public-key"], text=True, timeout=5).strip()
    result = base64.b64decode(raw, validate=True)
    if len(result) not in (0, 32):
        raise ValueError("invalid WireGuard public key")
    return result

class Agent:
    def __init__(self, tls_hash, workload, wg, hotkey, tsm_root=Path('/sys/kernel/config/tsm/report'), gpu_collector=None, cpu_collector=None):
        self._private = x25519.X25519PrivateKey.generate()
        self.pub = self._private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.tls_hash, self.workload, self.wg, self.hotkey = tls_hash, workload, wg, hotkey
        if not isinstance(hotkey, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{47,48}", hotkey):
            raise ValueError("invalid miner hotkey")
        binding.workload_digest(workload)
        self.root, self.gpu_collector = Path(tsm_root), gpu_collector or evidence.gpu_evidence
        self.cpu_collector = cpu_collector
        self.lock, self.recent = threading.Lock(), []

    def admit(self, source):
        with self.lock:
            now = time.monotonic()
            self.recent = [(t, ip) for t, ip in self.recent if now - t < 10]
            if len(self.recent) >= 6 or any(ip == source for _, ip in self.recent):
                return False
            self.recent.append((now, source))
            return True

    def bundle(self, nonce_hex, hotkey):
        if not isinstance(nonce_hex, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", nonce_hex):
            raise ValueError("invalid nonce")
        if not isinstance(hotkey, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{47,48}", hotkey):
            raise ValueError("invalid hotkey")
        if hotkey != self.hotkey:
            raise ValueError("hotkey mismatch")
        digest = binding.session_digest_v2(bytes.fromhex(nonce_hex), self.pub, self.tls_hash, self.wg, hotkey, binding.workload_digest(self.workload))
        gpus = self.gpu_collector(digest.hex())
        if not isinstance(gpus, list) or not gpus:
            raise ValueError("missing GPU evidence")
        clean = []
        for gpu in gpus:
            item = {k: gpu[k] for k in ("evidence", "certificate", "arch") if k in gpu}
            if not base64.b64decode(item["evidence"], validate=True) or not base64.b64decode(item["certificate"], validate=True):
                raise ValueError("empty GPU evidence")
            clean.append(item)
        ids = [nvidia.device_identity(base64.b64decode(g["certificate"], validate=True)) for g in clean]
        rd = binding.expected_report_data(digest, ids)
        if self.cpu_collector:
            cpu_raw = self.cpu_collector(rd, self.root)
        elif self.root.is_dir():
            cpu_raw = evidence.tsm_report(rd, self.root)
        else:
            cpu_raw = evidence.snp_ext_report(rd)
        out = cpu_raw['outblob']
        if not out:
            raise ValueError("empty CPU evidence")
        if cpu_raw['provider'] == 'tdx_guest':
            cpu = {"type": "tdx", "quote": base64.b64encode(out).decode()}
        elif cpu_raw['provider'] == 'sev_guest':
            certs = evidence.parse_snp_certs(cpu_raw['auxblob']) if cpu_raw['auxblob'] else {}
            leaf = certs.get('vlek') or certs.get('vcek')
            cpu = {"type": "snp", "report": base64.b64encode(out).decode()}
            if leaf:
                cpu['vcek'] = base64.b64encode(leaf).decode()
            if certs.get('ask') and certs.get('ark'):
                cpu['cert_chain'] = ''.join(x509.load_der_x509_certificate(certs[k]).public_bytes(serialization.Encoding.PEM).decode() for k in ('ask', 'ark'))
        else:
            raise ValueError("unknown CPU provider")
        return {"schema":"sn92-eu-tee-evidence/2", "binding":"v2", "miner_hotkey":hotkey,
                "validator_nonce":nonce_hex, "enclave_pubkey":self.pub.hex(), "tls_spki_sha256":self.tls_hash.hex(),
                "wg_pubkey":base64.b64encode(self.wg).decode(), "workload":self.workload,
                "agent_version":self.workload['agent_version'], "cpu":cpu, "gpu":{"evidence_list":clean}}

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *args):
        pass
    def parse_request(self):
        parsed = super().parse_request()
        if parsed:
            # Pot proxy only: request line and headers are complete, so the header budget gives way to the body budget.
            headers_complete = getattr(getattr(self.server, 'local', None), 'headers_complete', None)
            if headers_complete is not None:
                headers_complete()
        return parsed
    def reply(self, status, obj):
        body = json.dumps(obj, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True
    def source_allowed(self):
        # Without the pot proxy the connection-level check in process_request_thread has already refused disallowed
        # sources. With it, SN92_VALIDATOR_ALLOW guards everything except POST /v1/s1/decide: many validators call it
        # and the workload authenticates the signed request itself.
        allowed = getattr(self.server, 'allowed', None)
        if allowed is None or any(ipaddress.ip_address(self.client_address[0]) in net for net in allowed):
            return True
        self.reply(403, {'error':'forbidden'})
        return False
    def do_GET(self):
        if not self.source_allowed():
            return
        if self.path != '/healthz':
            return self.reply(404, {'error':'not found'})
        health = {'ok': True}
        if getattr(self.server, 'pot', None) is not None:
            health['scoring_transport'] = 's1-decide-v1'
        self.reply(200, health)
    def do_POST(self):
        if self.path == POT_PATH and getattr(self.server, 'pot', None) is not None:
            return self.pot_decide()
        if not self.source_allowed():
            return
        if self.path != '/attest':
            return self.reply(404, {'error':'not found'})
        try:
            if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
                return self.reply(400, {'error':'invalid request'})
            size_s = self.headers['Content-Length']
            if not re.fullmatch(r'[0-9]{1,8}', size_s):
                return self.reply(400, {'error':'invalid request'})
            size = int(size_s)
            if size > 4096:
                return self.reply(413, {'error':'request too large'})
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict) or set(request) != {'nonce', 'hotkey'}:
                raise ValueError('invalid request')
            if request['hotkey'] != self.server.agent.hotkey:
                return self.reply(403, {'error':'hotkey'})
            if not self.server.agent.admit(self.client_address[0]):
                return self.reply(429, {'error':'rate limited'})
            result = self.server.agent.bundle(request['nonce'], request['hotkey'])
            log('attestation completed')
            self.reply(200, result)
        except evidence.SDKUnavailable:
            log('NVIDIA attestation SDK unavailable', 'error')
            self.reply(503, {'error':'NVIDIA attestation SDK unavailable'})
        except Exception:
            log('attestation failed', 'error')
            self.reply(400, {'error':'attestation failed'})

    def pot_decide(self):
        """Pass a signed validator request to the loopback workload on the attested TLS key. Never logs bodies,
        headers, addresses or nonces."""
        pot = self.server.pot
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            return self.reply(400, {'error':'invalid request'})
        size_s = self.headers['Content-Length']
        if not re.fullmatch(r'[0-9]{1,8}', size_s):
            return self.reply(400, {'error':'invalid request'})
        if int(size_s) > POT_MAX_REQUEST:
            return self.reply(413, {'error':'request too large'})
        forward = {}
        for name, value in self.headers.items():
            canon = _AUTH_LOWER.get(name.lower())
            if canon is None:
                continue
            if canon in forward or '\r' in value or '\n' in value:   # duplicate auth header = smuggling attempt
                return self.reply(400, {'error':'invalid request'})
            forward[canon] = value
        body = self.rfile.read(int(size_s))   # under the connection's 30 s deadline, before taking a slot
        if len(body) != int(size_s):
            return self.reply(400, {'error':'invalid request'})
        if not pot.slots.acquire(blocking=False):
            return self.reply(503, {'error':'busy'})
        try:
            extend = getattr(getattr(self.server, 'local', None), 'extend', None)
            if extend is not None:
                extend(POT_DEADLINE)
            forward['Content-Type'] = 'application/json'
            forward['Content-Length'] = str(len(body))
            status, out, data = self.pot_upstream_call(pot, body, forward)
            if status is None:
                return self.reply(*out)
            self.send_response(status)
            for name, value in out:
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True
        finally:
            pot.slots.release()

    @staticmethod
    def pot_upstream_call(pot, body, forward):
        """Returns (status, headers, body) or (None, (error_status, error_obj), None). Total deadline pot.timeout."""
        conn = http.client.HTTPConnection(pot.host, pot.port, timeout=pot.timeout)
        expired = threading.Event()
        upstream_socket = None
        resp = None

        def expire():
            expired.set()
            sock = upstream_socket if upstream_socket is not None else conn.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        timer = threading.Timer(pot.timeout, expire)
        timer.daemon = True
        timer.start()
        stage = 'connect'
        try:
            conn.request('POST', POT_PATH, body=body, headers=forward)
            # HTTPConnection may detach the socket when a response will close it.
            upstream_socket = conn.sock
            if expired.is_set():
                raise TimeoutError
            stage = 'response'
            resp = conn.getresponse()
            length = resp.getheader('Content-Length')
            if length is not None and (not re.fullmatch(r'[0-9]{1,8}', length) or int(length) > POT_MAX_RESPONSE):
                return None, (502, {'error':'upstream response too large'}), None
            chunks, total = [], 0
            while total <= POT_MAX_RESPONSE:
                chunk = resp.read(min(65536, POT_MAX_RESPONSE + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            if expired.is_set():
                raise TimeoutError
            if total > POT_MAX_RESPONSE:
                return None, (502, {'error':'upstream response too large'}), None
            out = []
            for name, value in resp.getheaders():
                low = name.lower()
                canon = 'Content-Type' if low == 'content-type' else _AUTH_LOWER.get(low)
                if canon is None:
                    continue
                if any(n == canon for n, _ in out) or '\r' in value or '\n' in value:
                    return None, (502, {'error':'upstream failed'}), None
                out.append((canon, value))
            if not 200 <= resp.status <= 599:
                return None, (502, {'error':'upstream failed'}), None
            return resp.status, out, b''.join(chunks)
        except (socket.timeout, TimeoutError):
            log('pot upstream timeout', 'error')
            return None, (504, {'error':'upstream timeout'}), None
        except (OSError, http.client.HTTPException):
            if expired.is_set():
                log('pot upstream timeout', 'error')
                return None, (504, {'error':'upstream timeout'}), None
            if stage == 'connect':
                log('pot upstream unavailable', 'error')
                return None, (503, {'error':'upstream unavailable'}), None
            log('pot upstream failed', 'error')
            return None, (502, {'error':'upstream failed'}), None
        finally:
            timer.cancel()
            try:
                if resp is not None:
                    resp.close()
            finally:
                conn.close()


class PotProxy:
    def __init__(self, host, port, timeout=POT_UPSTREAM_TIMEOUT, concurrency=POT_MAX_CONCURRENCY):
        if not ipaddress.ip_address(host).is_loopback:  # IP literal only, no name resolution
            raise ValueError('pot upstream must be loopback')
        self.host, self.port, self.timeout = host, port, timeout
        self.slots = threading.BoundedSemaphore(concurrency)


class ConnectionLimits:
    """Admission budgets shared by all listeners, applied before any thread or TLS work (pot proxy enabled only).

    Only untrusted sources (outside SN92_VALIDATOR_ALLOW) consume the public pool and the per-source cap. All sources
    consume the global pool, so validators can use spare public slots as well as their reservation. Source addresses
    are transient accounting keys, never counter labels or log content.
    """
    def __init__(self, max_conn=None, reserved_conn=None, per_ip=None):
        self.max_conn = int(os.environ.get('SN92_MAX_CONN', '64')) if max_conn is None else max_conn
        self.reserved_conn = int(os.environ.get('SN92_RESERVED_CONN', '8')) if reserved_conn is None else reserved_conn
        self.per_ip = int(os.environ.get('SN92_MAX_CONN_PER_IP', '16')) if per_ip is None else per_ip
        if self.max_conn < 1 or not 0 <= self.reserved_conn <= self.max_conn or self.per_ip < 1:
            raise ValueError('invalid connection limits')
        self.lock = threading.Lock()
        self._connections = {}
        self._sources = {}
        self._public = 0
        self.rejected = {'total': 0, 'reserved': 0, 'source': 0}

    @property
    def active(self):
        with self.lock:
            return len(self._connections)

    def acquire(self, request, source, trusted, reserve):
        with self.lock:
            reason = None
            if len(self._connections) >= self.max_conn:
                reason = 'total'
            elif not trusted and self._public >= self.max_conn - (self.reserved_conn if reserve else 0):
                reason = 'reserved'
            elif not trusted and self._sources.get(source, 0) >= self.per_ip:
                reason = 'source'
            if reason is not None:
                self.rejected[reason] += 1
                return False
            self._connections[request] = (source, trusted)
            if not trusted:
                self._public += 1
                self._sources[source] = self._sources.get(source, 0) + 1
            return True

    def release(self, request):
        with self.lock:
            source, trusted = self._connections.pop(request)
            if not trusted:
                self._public -= 1
                self._sources[source] -= 1
                if not self._sources[source]:
                    del self._sources[source]


class AttestationServer(ThreadingHTTPServer):
    # Absorb short TCP bursts before the per-source and global admission checks.
    request_queue_size = 128
    daemon_threads = True
    pot = None
    allowed = None

    def __init__(self, *args, connection_limits=None, header_timeout=10, **kwargs):
        if not math.isfinite(header_timeout) or header_timeout <= 0:
            raise ValueError('invalid header timeout')
        # Not built here: with the pot proxy off the limiter is never used, so SN92_MAX_CONN* are never read.
        self._connection_limits = connection_limits
        self._limits_lock = threading.Lock()
        self.header_timeout = header_timeout
        self.local = threading.local()
        super().__init__(*args, **kwargs)

    @property
    def connection_limits(self):
        with self._limits_lock:
            if self._connection_limits is None:
                self._connection_limits = ConnectionLimits()
            return self._connection_limits

    def process_request(self, request, client_address):
        # Attestation-only (SN92_POT_UPSTREAM unset): no admission control, exactly as in 0.2.4.
        if self.pot is None:
            return super().process_request(request, client_address)
        allowed = self.allowed
        trusted = bool(allowed) and any(ipaddress.ip_address(client_address[0]) in net for net in allowed)
        if not self.connection_limits.acquire(request, client_address[0], trusted, reserve=bool(allowed)):
            self.close_request(request)  # no TLS, response, thread, or address-bearing log
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.connection_limits.release(request)
            raise

    def process_request_thread(self, request, client_address):
        connection = request
        timer = None
        deadline_lock = threading.Lock()
        deadline = 0
        expired = False
        limited = self.pot is not None   # same value as in process_request: the pot is fixed before serving starts

        def expire():
            nonlocal expired
            with deadline_lock:
                # A cancelled timer may already be waking up while a new deadline is armed.
                if time.monotonic() < deadline:
                    return
                expired = True
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        def arm(seconds):
            nonlocal timer, deadline
            with deadline_lock:
                now = time.monotonic()
                if expired or (timer is not None and now >= deadline):
                    raise TimeoutError('connection deadline')
                deadline = now + seconds
                if timer is not None:
                    timer.cancel()
                timer = threading.Timer(seconds, expire)
                timer.daemon = True
                timer.start()

        try:
            if limited:
                # One absolute deadline covers TLS AND the request line/headers: a peer sending a byte at a time
                # cannot keep either stage alive indefinitely.
                arm(self.header_timeout)
                request.settimeout(self.header_timeout)
                connection = self.context.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
                connection.do_handshake()
                request_deadline = time.monotonic() + REQUEST_DEADLINE
                def headers_complete():
                    arm(max(0, request_deadline - time.monotonic()))
                    connection.settimeout(REQUEST_DEADLINE)
                self.local.headers_complete = headers_complete
                self.local.extend = arm   # POST /v1/s1/decide raises the absolute deadline to POT_DEADLINE
                # The allowlist is applied per route in Handler: /attest and /healthz only.
                self.finish_request(connection, client_address)
            else:
                connection = self.context.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
                connection.settimeout(10)
                connection.do_handshake()
                connection.settimeout(30)
                # A socket timeout alone resets on each read; close at the absolute deadline.
                arm(REQUEST_DEADLINE)
                if self.allowed is not None and not any(ipaddress.ip_address(client_address[0]) in net for net in self.allowed):
                    body = b'{"error":"forbidden"}'
                    connection.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\nContent-Length: ' + str(len(body)).encode() + b'\r\nConnection: close\r\n\r\n' + body)
                else:
                    self.finish_request(connection, client_address)
        except (OSError, ssl.SSLError):
            pass
        except Exception:
            self.handle_error(connection, client_address)
        finally:
            self.local.extend = None
            self.local.headers_complete = None
            with deadline_lock:
                deadline = float('inf')
                if timer is not None:
                    timer.cancel()
            try:
                self.shutdown_request(connection)
            finally:
                if limited:
                    self.connection_limits.release(request)

    def handle_error(self, request, client_address):
        log('request handling failed', 'error')


def tls_context(tmpfs):
    # SSLContext needs file paths; reject non-tmpfs directories before placing the key there.
    resolved = os.path.realpath(tmpfs)
    mounts = []
    for line in Path('/proc/mounts').read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and (resolved == parts[1] or resolved.startswith(parts[1].rstrip('/') + '/')):
            mounts.append((len(parts[1]), parts[2]))
    if not mounts or max(mounts)[1] != 'tmpfs':
        raise ValueError('SN92_TLS_TMPDIR must be on tmpfs')
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'sn92-attest-agent')])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-dt.timedelta(minutes=1))
            .not_valid_after(now+dt.timedelta(days=1)).sign(key, hashes.SHA256()))
    spki = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(dir=resolved) as tmp:
        kp, cp = Path(tmp)/'key', Path(tmp)/'cert'
        kp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        os.chmod(kp, 0o600)
        cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        context.load_cert_chain(str(cp), str(kp))
    return context, hashlib.sha256(spki).digest()

def main():
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    hotkey = miner_hotkey()
    allowed = validator_allow()
    pot = pot_upstream()
    pot = PotProxy(*pot) if pot else None
    # Only the pot proxy widens who may connect, so only it gets admission control (invalid limits refuse to start).
    connection_limits = ConnectionLimits() if pot else None
    context, tls_hash = tls_context(os.environ.get('SN92_TLS_TMPDIR', '/run/sn92/tls'))
    agent = Agent(tls_hash, workload_file(os.environ.get('SN92_WORKLOAD_CONFIG', '/etc/sn92/workload.json')), wg_key(), hotkey)
    host = os.environ.get('SN92_LISTEN_HOST', '0.0.0.0')
    port = int(os.environ.get('SN92_LISTEN_PORT', '8443'))
    wg_host = os.environ.get('SN92_WG_LISTEN_HOST', '')
    # A wildcard bind already accepts traffic to the WireGuard address.
    hosts = [host] + ([wg_host] if wg_host and host not in ('0.0.0.0', '::', wg_host) else [])
    servers = []
    running = []
    try:
        for address in hosts:
            server = AttestationServer((address, port), Handler, connection_limits=connection_limits)
            servers.append(server)
            server.agent = agent
            server.context, server.allowed, server.pot = context, allowed, pot
        for server in servers[1:]:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            running.append(server)
        log('service started' + (' with pot proxy' if pot else ''))
        servers[0].serve_forever()
    finally:
        for server in running:
            server.shutdown()
        for server in servers:
            server.server_close()

if __name__ == '__main__':
    main()
