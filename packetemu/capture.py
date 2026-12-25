import collections
import http.client
import json
import re
import socket
import ssl
import subprocess
import threading
import time
from urllib.parse import urlsplit
from .common import CERT, ROOT, event, note, self_cmd

CA = CERT / "mitmproxy-ca-cert.pem"
PRIVATE = {"cookie", "set-cookie", "authorization", "proxy-authorization", "x-api-key", "x-auth-token"}
TRANSPORT = {
    "host",
    "accept-encoding",
    "transfer-encoding",
    "connection",
    "content-length",
    "content-encoding",
    "proxy-connection",
}


class History:
    """Bound both memory and UI update rate independently of the network rate."""

    def __init__(self):
        self.lock = threading.Lock()
        self.rows = collections.OrderedDict()
        self.pending = {}
        self.evicted = []
        self.memory = 0
        threading.Thread(target=self.flush, daemon=True).start()

    def add(self, row):
        size = len(json.dumps(row, ensure_ascii=False).encode())
        key = row["id"]
        with self.lock:
            old = self.rows.pop(key, None)
            if old:
                self.memory -= old[1]
            self.rows[key] = (row, size)
            self.memory += size
            self.pending[key] = {k: v for k, v in row.items() if k not in ("request", "response")}
            while len(self.rows) > 2500 or self.memory > 64 * 1024**2:
                idx, (_, length) = self.rows.popitem(last=False)
                self.memory -= length
                self.pending.pop(idx, None)
                self.evicted.append(idx)

    def flush(self):
        while True:
            time.sleep(0.22)
            with self.lock:
                if self.pending or self.evicted:
                    event("rows", dict(items=list(self.pending.values()), remove=self.evicted))
                    self.pending = {}
                    self.evicted = []

    def clear(self):
        with self.lock:
            self.rows.clear()
            self.memory = 0
            self.pending.clear()
            self.evicted.clear()

    def get(self, idx):
        with self.lock:
            if idx not in self.rows:
                raise ValueError("该记录已清除")
            return self.rows[idx][0]


class Proxy:
    def __init__(self, history, source="Mac"):
        self.history = history
        self.source = source
        self.lock = threading.RLock()
        self.worker = None
        self.port = 0
        self.socks = 0

    def state(self):
        active = self.worker is not None and self.worker.poll() is None
        return dict(active=active, port=self.port, socks=self.socks, ca=CA.exists())

    def start(self, port=8899, socks=0):
        with self.lock:
            if self.state()["active"]:
                return self.state()
            if not 1024 <= port <= 65535 or (socks and not 1024 <= socks <= 65535) or socks == port:
                raise ValueError("端口应为 1024 到 65535 之间不同的整数")
            for p in (port, socks):
                if p:
                    with socket.socket() as probe:
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        try:
                            probe.bind(("127.0.0.1", p))
                        except OSError:
                            raise ValueError(f"端口 {p} 已被占用，请在设置里更换") from None
            ready = threading.Event()
            with (ROOT / "logs/proxy.log").open("wb") as log:
                proc = subprocess.Popen(
                    self_cmd("--capture") + [str(port), str(socks)]
                    + (["--guest"] if self.source != "Mac" else []),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=log,
                )
            self.worker = proc
            self.port, self.socks = port, socks

            def read():
                for raw in proc.stdout:
                    try:
                        obj = json.loads(raw)
                        if obj.get("ready"):
                            ready.set()
                        elif "id" in obj:
                            self.history.add({**obj, "source": self.source})
                    except (ValueError, TypeError):
                        continue
                proc.stdout.close()
                proc.wait()
                ready.set()
                if self.worker is proc:
                    self.source == "Mac" and event("proxy", self.state())

            threading.Thread(target=read, daemon=True).start()
            if not ready.wait(25) or proc.poll() is not None:
                self.stop()
                raise RuntimeError("代理启动失败，查看本地 logs/proxy.log")
            self.source == "Mac" and event("proxy", self.state())
            note(f"{self.source} · 本地 HTTP / HTTPS 代理正在监听 127.0.0.1:{port}")
            return self.state()

    def stop(self):
        with self.lock:
            if self.worker and self.worker.poll() is None:
                self.worker.terminate()
                try:
                    self.worker.wait(4)
                except subprocess.TimeoutExpired:
                    self.worker.kill()
                    self.worker.wait()
            self.worker = None
            return self.state()

    def replay(self, idx, method, url, headers, body):
        if not self.state()["active"]:
            raise ValueError("请先启动代理")
        old = self.history.get(idx)
        src, dst = urlsplit(old["url"]), urlsplit(url)
        if (
            (src.scheme, src.hostname, src.port) != (dst.scheme, dst.hostname, dst.port)
            or dst.username
            or dst.password
        ):
            raise ValueError("重发仅允许原始站点，可编辑路径和查询参数")
        if dst.scheme not in ("http", "https") or method not in [
            "GET",
            "HEAD",
            "OPTIONS",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ]:
            raise ValueError("不支持此协议或方法")
        if (
            old.get("request", {}).get("truncated")
            or old.get("request", {}).get("encoding") == "base64"
        ):
            raise ValueError("仅支持完整的文本请求")
        # Repeated request fields carry order. Do not collapse them into a dict.
        clean = []
        for key, value in headers:
            if key.lower() not in TRANSPORT | PRIVATE and not key.startswith(":"):
                if not re.fullmatch(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+", key) or re.search(
                    r"[\r\n\0]", value
                ):
                    raise ValueError("无效的请求头")
                clean.append((key, value))
        path = (dst.path or "/") + ("?" + dst.query if dst.query else "")
        if dst.scheme == "https":
            conn = http.client.HTTPSConnection(
                "127.0.0.1", self.port, context=ssl.create_default_context(cafile=str(CA)), timeout=30
            )
            conn.set_tunnel(dst.hostname, dst.port or 443)
        else:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
            path = dst.scheme + "://" + dst.netloc + path
        try:
            payload = body.encode("utf-8")
            conn.putrequest(method, path, skip_host=True)
            conn.putheader("Host", dst.netloc)
            for key, value in clean:
                conn.putheader(key, value)
            if payload or method in ("POST", "PUT", "PATCH"):
                conn.putheader("Content-Length", str(len(payload)))
            conn.endheaders(payload)
            response = conn.getresponse()
            response.read(6 * 1024**2)
            return response.status
        finally:
            conn.close()
