"""Local HTTP debugging rules. Each proxy watches the same atomically replaced file."""
import asyncio
import base64
import json
import re
import sys
import threading
import uuid
from urllib.parse import urlsplit

from .common import ROOT, read_json, save_json, send
from .export import TOKEN

PATH = ROOT / "rules.json"
KINDS = ("remote", "local", "break")
MAX_TEXT = 1024 * 1024
MANAGED = {"host", "transfer-encoding", "content-length", "connection", "content-encoding",
           "upgrade", "proxy-authorization", "proxy-connection"}


def location(data, target=False):
    result = {k: str(data.get(k, "")).strip() for k in ("scheme", "host", "port", "path", "query")}
    scheme, host, port, path, query = result.values()
    if scheme not in ("", "http", "https"):
        raise ValueError("协议仅支持 HTTP 或 HTTPS")
    if not host and not target:
        raise ValueError("请填写来源主机")
    if host:
        if not re.fullmatch(r"[\w.-]+|\[[0-9a-fA-F:.]+\]", host):
            raise ValueError("主机只填域名或 IP，不含协议和端口")
        urlsplit("http://" + host)
    if port and not (port.isdecimal() and 1 <= int(port) <= 65535):
        raise ValueError("端口应在 1 到 65535 之间")
    if path and (not path.startswith("/") or "?" in path or "*" in path[:-1]):
        raise ValueError("路径请以 / 开头，* 只能出现在末尾，参数请单独填写")
    if re.search(r"[\x00-\x20\x7f#\\]", path + query):
        raise ValueError("路径或参数包含无效字符，请先做 URL 编码")
    result["host"] = host.lower()
    result["query"] = query.removeprefix("?")
    return result


def local_body(item):
    if item.get("encoding") == "base64":
        try:
            return base64.b64decode(item["body"], validate=True)
        except ValueError:
            raise ValueError("请填写有效的 Base64 正文，或改用文本模式") from None
    return item["body"].encode()


def validate(config):
    result = {}
    for kind in KINDS:
        group = config.get(kind, {})
        items = []
        for rule in group.get("items", []):
            src = location(rule["from"])
            method = rule.get("method", "").upper()
            if method and not TOKEN.fullmatch(method):
                raise ValueError("请求方法无效")
            item = {"from": src, "method": method, "enabled": bool(rule.get("enabled", True)),
                    "sensitive": bool(rule.get("sensitive", True))}
            if kind == "remote":
                target = location(rule["to"], True)
                if not any(target.values()):
                    raise ValueError("请至少指定一个目标字段")
                item.update(to=target, preserve=bool(rule.get("preserve")))
            elif kind == "local":
                mime, body = rule["mime"], rule["body"]
                status = status_code(rule["status"])
                if not mime or re.search(r"[^\x20-\x7e]", mime):
                    raise ValueError("请检查 Content-Type")
                if len(local_body(rule)) > MAX_TEXT:
                    raise ValueError("本地响应最多 1 MiB")
                item.update(status=status, mime=mime, body=body)
                if rule.get("encoding") == "base64":
                    item["encoding"] = "base64"
            else:
                if rule["phase"] not in ("request", "response", "both"):
                    raise ValueError("请选择断点阶段")
                item["phase"] = rule["phase"]
            items.append(item)
        result[kind] = dict(enabled=bool(group.get("enabled")), items=items)
    if len(json.dumps(result, ensure_ascii=False).encode()) > 8 * MAX_TEXT:
        raise ValueError("规则配置总计不能超过 8 MiB")
    return result


def status_code(value):
    if not str(value).isdecimal() or not 200 <= int(value) <= 599:
        raise ValueError("状态码应在 200 到 599 之间")
    return int(value)


def load():
    try:
        return validate(read_json(PATH, {}))
    except (ValueError, KeyError, AttributeError, TypeError):
        return validate({})


def save(config):
    config = validate(config)
    save_json(PATH, config)
    return config


def match(group, request):
    if not group["enabled"]:
        return None
    path, _, query = request.path.partition("?")
    for rule in group["items"]:
        if not rule["enabled"] or rule["method"] and rule["method"] != request.method:
            continue
        src = rule["from"]
        if (src["host"].strip("[]") != request.host.lower()
                or src["port"] and int(src["port"]) != request.port
                or src["scheme"] and src["scheme"] != request.scheme):
            continue
        compare = str if rule["sensitive"] else str.lower
        pattern = compare(src["path"])
        if pattern and not (compare(path).startswith(pattern[:-1]) if pattern.endswith("*")
                            else compare(path) == pattern):
            continue
        if not src["query"] or compare(src["query"]) == compare(query):
            return rule
    return None


def remap(request, rule):
    dest = rule["to"]
    old_host = request.host_header
    original = (request.scheme, request.host, request.port)
    scheme = dest["scheme"] or request.scheme
    host = dest["host"].strip("[]") or request.host
    port = int(dest["port"] or (request.port if request.scheme == scheme else
                               443 if scheme == "https" else 80))
    path, sep, query = request.path.partition("?")
    new_path = dest["path"] or path
    if dest["path"].endswith("*"):
        prefix = rule["from"]["path"].removesuffix("*")
        new_path = new_path[:-1] + path[len(prefix):]
    elif rule["from"]["path"].endswith("*") and dest["path"].endswith("/"):
        new_path += path[len(rule["from"]["path"]) - 1:].lstrip("/")
    request.scheme, request.port, request.host = scheme, port, host
    request.path = new_path + ("?" + dest["query"] if dest["query"] else sep + query)
    if rule["preserve"] and old_host:
        request.host_header = old_host
    else:
        request.host_header = urlsplit(request.url).netloc
    if original != (scheme, host, port):
        for name in ("authorization", "proxy-authorization", "cookie", "x-api-key", "x-auth-token"):
            request.headers.pop(name, None)


def validate_edit(edit):
    if edit.get("path") is not None:
        path = edit["path"]
        if not path.startswith("/") or re.search(r"[\x00-\x20\x7f#]", path):
            raise ValueError("路径须以 / 开头，不能有空格或换行")
    if "status" in edit:
        status_code(edit["status"])
    if "body" in edit and len(edit["body"].encode()) > MAX_TEXT:
        raise ValueError("编辑内容最多 1 MiB")
    for key, value in edit.get("headers", []):
        if not TOKEN.fullmatch(key) or key.lower() in MANAGED or re.search(r"[\r\n\0]", value):
            raise ValueError("无效或由代理管理的头字段 " + key)


def apply_edit(message, edit, phase):
    if phase == "request" and "path" in edit:
        message.path = edit["path"]
    if phase == "response" and "status" in edit:
        message.status_code = int(edit["status"])
        message.reason = ""
    if "headers" in edit:
        keep = [(k, v) for k, v in message.headers.fields if k.decode().lower() in MANAGED]
        message.headers.fields = keep + [(k.encode(), v.encode()) for k, v in edit["headers"]]
    if "body" in edit:
        for name in ("content-encoding", "transfer-encoding", "etag", "content-md5"):
            message.headers.pop(name, None)
        message.content = edit["body"].encode()
    if phase == "response" and message.status_code in (204, 304):
        message.content = b""


class DebugRules:
    """Pause just the matched flow, with decisions on a private parent pipe."""

    def __init__(self):
        self.config = validate({})
        self.version = None
        self.waiting = {}

    def refresh(self):
        try:
            stat = PATH.stat()
            version = (stat.st_ino, stat.st_mtime_ns)
        except FileNotFoundError:
            version = None
        if version != self.version:
            self.config, self.version = load(), version
        return self.config

    def running(self):
        loop = asyncio.get_running_loop()

        def listen():
            for line in sys.stdin.buffer:
                loop.call_soon_threadsafe(self.resolve, json.loads(line))
            loop.call_soon_threadsafe(self.release)

        threading.Thread(target=listen, daemon=True).start()

    def resolve(self, command):
        future = self.waiting.get(command["token"])
        if future and not future.done():
            future.set_result(command)

    def release(self):
        for future in self.waiting.values():
            if not future.done():
                future.set_result({})

    async def pause(self, flow, phase, rule):
        if not rule or rule["phase"] not in (phase, "both"):
            return
        msg = getattr(flow, phase)
        if len(self.waiting) >= 24 or msg.stream or msg.raw_content is None:
            flow.metadata["debugNote"] = "断点已跳过（流式内容或等待队列已满）"
            return
        body = None
        if len(msg.raw_content) <= 262144:
            try:
                text = msg.content.decode()
                if len(text.encode()) <= 262144 and "\0" not in text:
                    body = text
            except (ValueError, AttributeError):
                pass
        token = uuid.uuid4().hex
        future = self.waiting[token] = asyncio.get_running_loop().create_future()
        try:
            send({"breakpoint": dict(
                token=token, phase=phase, url=flow.request.url, method=flow.request.method,
                path=flow.request.path, status=getattr(msg, "status_code", None), body=body,
                headers=[(k, v) for k, v in msg.headers.items(multi=True) if k.lower() not in MANAGED],
            )})
            for _ in range(240):
                if future.done() or not self.refresh()["break"]["enabled"]:
                    break
                await asyncio.wait([future], timeout=0.5)
            decision = future.result() if future.done() else {}
            if decision.get("drop"):
                flow.kill()
            elif decision.get("edit"):
                apply_edit(msg, decision["edit"], phase)
                flow.metadata["debugNote"] = "Break · 已修改" + ("请求" if phase == "request" else "响应")
        finally:
            self.waiting.pop(token, None)
            send({"resolved": token})

    async def request(self, flow):
        from mitmproxy import http

        config = self.refresh()
        req = flow.request
        if req.method == "CONNECT" or req.headers.get("upgrade"):
            return
        if req.host == "probe.packetemu.test" and re.fullmatch(r"/[a-f0-9]{32}", req.path):
            flow.response = http.Response.make(200, req.path[1:].encode(), {
                "Content-Type": "text/plain", "Cache-Control": "no-store",
            })
            flow.metadata["debugNote"] = "PacketEmu · 代理连通性测试"
            return
        bp = match(config["break"], req)
        if bp:
            flow.metadata["breakRule"] = bp
        await self.pause(flow, "request", bp)
        if flow.error:
            return
        local = match(config["local"], req)
        if local:
            body = b"" if req.method == "HEAD" or local["status"] in (204, 304) else local_body(local)
            flow.response = http.Response.make(local["status"], body, {
                "Content-Type": local["mime"], "Cache-Control": "no-store",
            })
            flow.metadata["debugNote"] = "Map Local · 本地响应"
            return
        remote = match(config["remote"], req)
        if remote:
            source = req.url
            remap(req, remote)
            flow.metadata["debugNote"] = f"Map Remote · {source} → {req.url}"

    async def response(self, flow):
        if self.refresh()["break"]["enabled"] and not flow.websocket:
            await self.pause(flow, "response", flow.metadata.get("breakRule"))
