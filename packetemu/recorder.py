"""Run the proxy in an isolated worker. Only local clients can connect."""

import time
import base64
import zlib
from .common import CERT, send

LIMIT = 256 * 1024


def payload(raw):
    raw = raw or b""
    sample = raw[:LIMIT]
    try:
        body = sample.decode("utf-8")
        if "\0" in body:
            raise ValueError()
        return dict(body=body, encoding="text", truncated=len(raw) > LIMIT)
    except ValueError:
        return dict(
            body=base64.b64encode(sample).decode("ascii"),
            encoding="base64",
            truncated=len(raw) > LIMIT,
        )


def message(m):
    if m is None:
        return {}
    if m.raw_content is None:
        return dict(
            headers=list(m.headers.items(multi=True)),
            size=0,
            truncated=True,
            body="",
            encoding="text",
        )
    raw = m.raw_content
    data = raw
    if len(raw) < 4 * LIMIT:
        try:
            data = m.get_content(strict=False) or b""
        except Exception:
            pass
    return dict(headers=list(m.headers.items(multi=True)), size=len(raw), **payload(data))


def request_message(q):
    result = message(q)
    # Preview may be decoded or clipped. Only retain a second representation
    # when the original cannot be reconstructed from the preview itself.
    if q.raw_content is not None and (result["truncated"] or q.headers.get("content-encoding")):
        result["wire"] = base64.b64encode(q.raw_content).decode("ascii")
    return result


class StreamPreview:
    """Keep a bounded preview while forwarding the original wire bytes immediately."""

    def __init__(self, kind, encoding):
        self.kind = kind
        self.last = None
        self.size = 0
        self.data = bytearray()
        self.encoding = encoding
        self.decoder = (
            zlib.decompressobj(31 if encoding == "gzip" else 15)
            if encoding in ("gzip", "deflate")
            else None
        )
        self.invalid = False

    def add(self, chunk):
        self.size += len(chunk)
        left = LIMIT + 1 - len(self.data)
        if left > 0 and not self.invalid:
            try:
                self.data.extend(
                    self.decoder.decompress(chunk, left) if self.decoder else chunk[:left]
                )
            except zlib.error:
                self.invalid = True

    def message(self, response):
        result = payload(bytes(self.data))
        result["truncated"] |= self.invalid
        return dict(headers=list(response.headers.items(multi=True)), size=self.size, **result)


class Recorder:
    def __init__(self, guest=False):
        self.guest = guest
        self.tunnels = {}
        self.streams = {}

    @staticmethod
    def endpoint(context, sni):
        dst = context.server.address
        if not dst:
            return None
        return (dst[0].lower(), dst[1], (sni or dst[0]).lower())

    def tls_clienthello(self, data):
        # Scoped to this device and exact destination. Never resend an HTTP
        # request. The client retains end-to-end TLS and validates the peer.
        key = self.endpoint(data.context, data.client_hello.sni)
        if self.tunnels.get(key, 0) <= time.monotonic():
            self.tunnels.pop(key, None)
            return
        data.ignore_connection = True
        send(
            dict(
                id=str(data.context.client.id),
                ts=time.time(),
                protocol="TLS",
                method="TLS",
                status=0,
                host=key[2],
                url=key[2],
                phase="tunnel",
                path="加密直通 · 仅连接信息",
                note="此前客户端拒绝了调试证书。这次连接保留端到端加密，无法查看正文或确认 HTTP 状态。",
            )
        )

    def running(self):
        send({"ready": True})

    def request(self, f):
        self.http(f, "pending")

    def responseheaders(self, f):
        headers = f.response.headers
        mime = headers.get("content-type", "").split(";")[0].strip().lower()
        kind = {"text/event-stream": "SSE", "application/x-ndjson": "NDJSON"}.get(mime)
        if not kind:
            return
        preview = StreamPreview(kind, headers.get("content-encoding", "").lower())
        self.streams[f.id] = preview

        def forward(chunk):
            if chunk:
                preview.add(chunk)
                now = time.monotonic()
                if preview.last is None or now - preview.last >= 0.25:
                    preview.last = now
                    self.http(f, "streaming")
            return chunk

        f.response.stream = forward

    def response(self, f):
        try:
            self.http(f, "response")
        finally:
            self.streams.pop(f.id, None)

    def error(self, f):
        try:
            self.http(f, "error")
        finally:
            self.streams.pop(f.id, None)

    def http(self, f, stage):
        q, r = f.request, f.response
        if not q:
            return
        now = time.time()
        preview = self.streams.get(f.id)
        proto = q.scheme.upper()
        if q.headers.get("upgrade", "").lower() == "websocket" or f.websocket:
            proto = "WSS" if q.scheme == "https" else "WS"
        elif "application/grpc" in q.headers.get("content-type", ""):
            proto = "gRPC"
        send(
            dict(
                id=f.id,
                ts=q.timestamp_start,
                method=q.method,
                protocol=proto,
                host=q.pretty_host,
                url=q.pretty_url,
                path=q.path,
                version=q.http_version,
                phase=stage,
                status=r.status_code if r else 0,
                stream=preview.kind if preview else "",
                size=preview.size if preview else len(r.raw_content or b"") if r else 0,
                duration=round((now - q.timestamp_start) * 1000),
                error=str(f.error) if f.error else "",
                note=getattr(f, "metadata", {}).get("debugNote") or (
                    "连接在收到完整响应前关闭。请求可能已送达，未自动重发。"
                    if f.error and "closed" in str(f.error).lower()
                    else ""
                ),
                request=request_message(q),
                response=preview.message(r) if preview and r else message(r),
            )
        )

    def websocket_message(self, f):
        m = f.websocket.messages[-1]
        send(
            dict(
                id=f"{f.id}-{len(f.websocket.messages)}",
                ts=m.timestamp,
                method="SEND" if m.from_client else "RECV",
                protocol="WSS" if f.request.scheme == "https" else "WS",
                host=f.request.pretty_host,
                url=f.request.pretty_url,
                path=f.request.path,
                status=101,
                size=len(m.content),
                request=payload(m.content) if m.from_client else {},
                response={} if m.from_client else payload(m.content),
            )
        )

    def tls_failed_client(self, data):
        key = self.endpoint(data.context, data.conn.sni)
        if not key:
            return
        h = key[2]
        err = str(data.conn.error or "")
        rejected = any(
            t in err.lower()
            for t in ("does not trust", "unknown ca", "certificate unknown", "bad certificate")
        )
        note = ""
        if rejected:
            note = "客户端拒绝调试证书。"
            if self.guest and h != "probe.packetemu.test":
                if len(self.tunnels) >= 256:
                    self.tunnels.pop(next(iter(self.tunnels)))
                self.tunnels[key] = time.monotonic() + 300
                note += "该设备在接下来的 5 分钟内对这个目标的新连接使用加密直通，只记录连接信息。"
            else:
                note += "请确认调试客户端信任本机 CA。"
        send(
            dict(
                id=str(data.conn.id),
                ts=time.time(),
                protocol="TLS",
                method="TLS",
                status=0,
                host=str(h),
                url=str(h),
                path="客户端未完成 TLS 握手",
                phase="error",
                note=note,
                error=str(
                    data.conn.error or "请检查客户端是否信任调试 CA，或使用应用提供的调试构建。"
                ),
            )
        )


async def serve(port, socks, guest=False):
    from mitmproxy import master, addons, options
    from .rules import DebugRules

    modes = [f"regular@127.0.0.1:{port}"]
    if socks:
        modes.append(f"socks5@127.0.0.1:{socks}")
    opts = options.Options(mode=modes, confdir=str(CERT), listen_host="127.0.0.1")
    server = master.Master(opts)
    server.addons.add(*addons.default_addons(), DebugRules(), Recorder(guest))
    opts.update(connection_strategy="lazy", stream_large_bodies="5m", http2=True)
    await server.run()
