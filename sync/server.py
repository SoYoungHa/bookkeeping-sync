"""Only the phone protocol is exposed here. No dashboard or file routes."""
import datetime as dt
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address, ip_network
import json
import hashlib
import os
from pathlib import Path
import re
import secrets
import ssl
import threading
import time
from collections import deque

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from ledger import encode, synchronize

PORT = 18766
PRIVATE = [ip_network(x) for x in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")]


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def https_context(folder, addr):
    folder.mkdir(parents=True, exist_ok=True)
    key_file, cert_file = folder / "phone.key", folder / "phone.pem"
    if not key_file.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        with key_file.open("xb") as f:
            f.write(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    else:
        key = ser.load_pem_private_key(key_file.read_bytes(), None)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Bookkeeping Local")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(addr))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_file.write_bytes(cert.public_bytes(ser.Encoding.PEM))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_file), str(key_file))
    pub = key.public_key().public_bytes(ser.Encoding.DER, ser.PublicFormat.SubjectPublicKeyInfo)
    return ctx, b64(hashlib.sha256(pub).digest())


class Pairing:
    def __init__(self, folder):
        self.path = folder / "devices.json"
        self.lock = threading.RLock()
        self.devices = json.loads(self.path.read_text("utf8")) if self.path.exists() else {}
        self.invite = None
        self.until = 0
        self.request = None
        self.logs = deque(maxlen=20)

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(encode(self.devices))
        os.replace(tmp, self.path)

    def issue(self):
        with self.lock:
            self.invite = secrets.token_urlsafe(24)
            self.until = time.time() + 180
            self.request = None
            return self.invite

    def revoke(self):
        with self.lock:
            self.devices.clear()
            self.request = self.invite = None
            self.until = 0
            self.save()
            self.logs.append(time.strftime("%H:%M:%S") + "  已撤销全部设备授权")

    def check(self, token):
        with self.lock:
            return self.devices.get(token, {}).get("expires", 0) > time.time()

    def pair(self, token, obj):
        with self.lock:
            if self.check(token):
                return 200, {"paired": True}
            secret, code = obj.get("invite"), obj.get("code")
            if not (self.invite and isinstance(secret, str) and secret.isascii()
                    and time.time() < self.until and secrets.compare_digest(secret, self.invite)
                    and isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code)):
                return 403, {"error": "请重新扫码"}
            if not self.request:
                self.request = (token, code)
                self.logs.append(time.strftime("%H:%M:%S") + "  收到新手机配对请求，等待确认")
            if self.request != (token, code):
                return 409, {"error": "已有配对请求，请刷新二维码"}
            return 202, {"waiting": True}

    def decide(self, request, allow):
        with self.lock:
            if not request or request != self.request or time.time() >= self.until:
                return False
            if allow:
                self.devices[request[0]] = {"expires": int(time.time()) + 90 * 86400}
                self.save()
                self.logs.append(time.strftime("%H:%M:%S") + "  已批准新设备授权")
            else:
                self.logs.append(time.strftime("%H:%M:%S") + "  已拒绝配对请求")
            self.invite = self.request = None
            self.until = 0
            return True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, data):
        raw = encode(data)
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()

    def _drain_small_body(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if 0 < size <= 4096:
                self.rfile.read(size)
        except Exception:
            pass

    def do_POST(self):
        pair = self.server.pairing
        if self.path not in ("/v1/pair", "/v1/sync"):
            self._drain_small_body()
            return self.reply(404, {})
        auth = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", self.headers.get("Authorization", ""))
        if not auth or self.headers.get("Origin") or self.headers.get_content_type() != "application/json":
            self._drain_small_body()
            return self.reply(403, {})
        key = hashlib.sha256(auth[1].encode()).hexdigest()
        if self.path == "/v1/sync" and not pair.check(key):
            self._drain_small_body()
            return self.reply(401, {})
        try:
            limit = 1024 if self.path == "/v1/pair" else 2_000_000
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= limit:
                return self.reply(413, {})
            obj = json.loads(self.rfile.read(size))
            if not isinstance(obj, dict):
                raise ValueError()
            if self.path == "/v1/pair":
                return self.reply(*pair.pair(key, obj))
            with pair.lock:
                if not pair.check(key):
                    return self.reply(401, {})
                ro = bool(self.server.read_only)
                out = synchronize(obj, read_only=ro)
                ts = time.strftime("%H:%M:%S")
                ok_count = sum(1 for item in out["results"] if "error" not in item)
                err_count = sum(1 for item in out["results"] if "error" in item)
                if ok_count or err_count:
                    msg = f"{ts}  同步完成 · 写入 {ok_count} 笔"
                    if err_count:
                        msg += f" · 拦截 {err_count} 笔"
                elif "snapshot" in out:
                    total = len(out["snapshot"]["entries"])
                    msg = f"{ts}  已推送最新账本（共 {total} 笔）"
                else:
                    msg = f"{ts}  已对账 · 手机账本已是最新"
                pair.logs.append(msg)
            self.reply(200, out)
        except (ValueError, TypeError, RecursionError, OverflowError):
            self.reply(400, {"error": "请求内容不正确"})
        except OSError:
            return
        except Exception:
            self.reply(500, {"error": "账本暂不可用"})


class PhoneServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, folder, addr, prefix, port=PORT, *, testing=False, read_only=False):
        ip = ip_address(addr)
        self.net = ip_network(f"{addr}/{prefix}", strict=False)
        if not (testing and ip.is_loopback) and not any(self.net.subnet_of(n) for n in PRIVATE):
            raise ValueError("仅允许私有局域网地址")
        self.ctx, self.pin = https_context(folder, addr)
        self.pairing = Pairing(folder)
        self.read_only = bool(read_only)
        self.active = True
        self.slots = threading.BoundedSemaphore(8)
        super().__init__((addr, port), Handler)

    def verify_request(self, sock, client):
        return self.active and ip_address(client[0]) in self.net and self.slots.acquire(False)

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(12)
            with self.ctx.wrap_socket(request, server_side=True) as secured:
                if self.active:
                    self.finish_request(secured, client_address)
        except (OSError, ssl.SSLError):
            pass
        finally:
            request.close()
            self.slots.release()

    def stop(self):
        self.active = False
        self.shutdown()
        self.server_close()
