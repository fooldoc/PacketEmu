import collections
import http.client
import json
import re
import socket
import ssl
import subprocess
import threading
import time
from urllib.parse import parse_qsl, urlsplit
from .export import original, unavailable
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


def content_fields(row):
    # Search only representations the inspector can display, never the wire copy.
    for side in ("request", "response"):
        message = row.get(side) or {}
        yield side, "raw", message.get("body", "")
        for name, value in message.get("headers", []):
            yield side, "headers", name
            yield side, "headers", value
    query = row.get("url", "").partition("#")[0].partition("?")[2]
    for name, value in parse_qsl(query, keep_blank_values=True):
        yield "request", "params", name
        yield "request", "params", value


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

    def search(self, query, ids):
        if not query or len(query) > 512:
            raise ValueError("请输入 1 到 512 个字符")
        needle = query.lower()
        # Do not hold up recording or eviction while scanning retained previews.
        with self.lock:
            snapshot = [self.rows[key][0] for key in ids if key in self.rows]
        results = {}
        for row in snapshot:
            for side, part, text in content_fields(row):
                lower = text.lower()
                start = lower.find(needle)
                if start < 0:
                    continue
                end = start + len(query)
                # Unicode lowercasing can expand characters, shifting offsets.
                if len(lower) != len(text) or len(needle) != len(query):
                    match = re.search(re.escape(query), text, re.IGNORECASE)
                    if not match:
                        continue
                    start, end = match.span()
                results[row["id"]] = dict(
                    side=side,
                    part=part,
                    before=text[max(0, start - 12):start],
                    match=text[start:end],
                    after=text[end:end + 24],
                )
                break
        return results


class Proxy:
    def __init__(self, history, source="Mac"):
        self.history = history
        self.source = source
        self.lock = threading.RLock()
        self.worker = None
        self.port = 0
        self.socks = 0
        self.breaks = {}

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
                    stdin=subprocess.PIPE,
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
                        elif "breakpoint" in obj:
                            item = dict(obj["breakpoint"], source=self.source)
                            self.breaks[item["token"]] = proc
                            event("breakpoint", item)
                        elif "resolved" in obj:
                            self.breaks.pop(obj["resolved"], None)
                            event("resolved", obj["resolved"])
                        elif "id" in obj:
                            self.history.add({**obj, "source": self.source})
                    except (ValueError, TypeError):
                        continue
                for token, owner in self.breaks.copy().items():
                    if owner is proc:
                        self.breaks.pop(token, None)
                        event("resolved", token)
                proc.stdin.close()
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

    def resume(self, decision):
        with self.lock:
            proc = self.breaks.get(decision["token"])
            if not proc or proc is not self.worker or proc.poll() is not None:
                return False
            proc.stdin.write((json.dumps(decision) + "\n").encode())
            proc.stdin.flush()
            return True

    def repeat(self, idx):
        row = self.history.get(idx)
        if reason := unavailable(row):
            raise ValueError(reason)
        req = row["request"]
        return self._send(row, row["method"], row["url"], req["headers"], original(req), True)

    def replay(self, idx, method, url, headers, body):
        row = self.history.get(idx)
        if row.get("request", {}).get("truncated") or row.get("request", {}).get("encoding") == "base64":
            raise ValueError("仅支持完整的文本请求")
        return self._send(row, method, url, headers, body.encode(), False)

    def _send(self, old, method, url, headers, payload, repeat):
        if not self.state()["active"]:
            raise ValueError("请先启动代理")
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
        # Repeated request fields carry order. Do not collapse them into a dict.
        clean = []
        omit = (TRANSPORT | PRIVATE) - ({"content-encoding"} if repeat else set())
        for key, value in headers:
            if key.lower() not in omit and not key.startswith(":"):
                if not re.fullmatch(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+", key) or re.search(
                    r"[\r\n\0]", value
                ):
                    raise ValueError("无效的请求头")
                clean.append((key, value))
        path = (dst.path or "/") + ("?" + dst.query if dst.query else "")
        if dst.scheme == "https":
            conn = http.client.HTTPSConnection(
                "127.0.0.1", self.port, context=ssl.create_default_context(cafile=str(CA)), timeout=130
            )
            conn.set_tunnel(dst.hostname, dst.port or 443)
        else:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=130)
            path = dst.scheme + "://" + dst.netloc + path
        try:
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
