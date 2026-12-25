"""Opt-in macOS proxy routing, either by exact hostname or globally."""
import http.server
import json
from pathlib import Path
import re
import secrets
import select
import subprocess
import threading

from .common import ROOT, read_json, run, save_json

BACKUP = ROOT / "simulator-pac.json"


def helper_path():
    helper = Path(__file__).with_name("ProxySettings")
    if not helper.exists():
        helper = Path(__file__).resolve().parents[1] / "build/ProxySettings"
    return helper


def network(op, **data):
    return run(helper_path(), input=json.dumps(dict(op=op, **data)), timeout=60)


def finish(proc):
    # Closing stdin tells the native session to restore exactly the configuration
    # it installed. The same happens if the worker disappears without notice.
    try:
        _, error = proc.communicate(timeout=65)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RuntimeError("系统代理还原超时，请检查 Mac 网络设置") from None
    if proc.returncode:
        raise RuntimeError(error.strip()[-400:] or "系统代理配置失败")


def launch(info):
    proc = subprocess.Popen([helper_path()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    try:
        proc.stdin.write(json.dumps(dict(op="start", **info)) + "\n")
        proc.stdin.flush()
        if not select.select([proc.stdout], [], [], 90)[0]:
            raise RuntimeError("等待 Mac 网络设置授权超时")
        if proc.stdout.readline().strip() != "READY":
            raise RuntimeError("未能启用系统代理")
        return proc
    except Exception:
        finish(proc)
        raise


def services():
    return sorted(json.loads(network("list")), key=lambda s: not s["primary"])


def domains(text):
    hosts = sorted(set(re.split(r"[\s,，]+", text.strip().lower())))
    if len(hosts) > 100 or any(not re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{1,63}", h)
            or len(h) > 253 for h in hosts):
        raise ValueError("请填写完整域名，用逗号或空格分隔，不含协议、端口和通配符")
    return hosts


def script_for(hosts, port, *, global_capture=False):
    # An empty list must never implicitly enable global capture.
    proxy = f"PROXY 127.0.0.1:{port}; DIRECT"
    if global_capture:
        return (
            "function FindProxyForURL(url, host) {\n"
            "  host = host.toLowerCase();\n"
            '  if (!/^https?:/i.test(url) || host === "localhost" || host === "::1" ||\n'
            '      host === "[::1]" || /^127\\./.test(host)) return "DIRECT";\n'
            f'  return "{proxy}";\n}}\n'
        ).encode()
    names = json.dumps([*hosts, "probe.packetemu.test"])
    return (
        "function FindProxyForURL(url, host) {\n"
        f"  var hosts = {names};\n"
        "  for (var i=0; i<hosts.length; ++i) {\n"
        f'    if (host.toLowerCase() === hosts[i]) return "{proxy}";\n'
        '  }\n  return "DIRECT";\n}\n'
    ).encode()


def serve(hosts, port, *, global_capture=False):
    path = "/" + secrets.token_hex(16) + ".pac"
    script = script_for(hosts, port, global_capture=global_capture)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != path:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ns-proxy-autoconfig")
            self.send_header("Content-Length", str(len(script)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(script)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}{path}"


class Routing:
    def __init__(self):
        self.server = None
        self.session = None
        self.info = read_json(BACKUP, None)

    def status(self):
        if self.info:
            return {k: self.info[k] for k in ("service", "name", "hosts", "id")} | {
                "global": self.info.get("global_capture", False)
            }

    def start(self, udid, service, text, port, *, global_capture=False):
        hosts = [] if global_capture else domains(text)
        if self.info:
            raise ValueError("请先关闭已有的系统代理接入")
        choices = services()
        if global_capture and not service:
            selected = next((s for s in choices if s["primary"]), None)
            if not selected:
                raise ValueError("未找到当前联网的 Mac 网络服务，请检查网络连接")
            service = selected["id"]
        else:
            selected = next((s for s in choices if s["id"] == service), None)
        if not selected:
            raise ValueError("请选择当前联网的网络服务")
        self.server, url = serve(hosts, port, global_capture=global_capture)
        self.info = dict(id=udid, service=service, name=selected["name"], hosts=hosts,
                         url=url, previous=selected["previous"], global_capture=global_capture)
        try:
            save_json(BACKUP, self.info)
            self.session = launch(self.info)
            current = next((s for s in services() if s["id"] == service), None)
            config = current["previous"] if current else {}
            if not config.get("ProxyAutoConfigEnable") or config.get("ProxyAutoConfigURLString") != url:
                raise RuntimeError("系统自动代理未生效，请检查网络配置权限")
        except Exception:
            self.stop()
            raise
        return self.status()

    def stop(self):
        if not self.info:
            return
        if self.session is not None:
            session, self.session = self.session, None
            finish(session)
        # Only restore a PAC URL that we still own. Never change a new proxy.
        current = next((s for s in services() if s["id"] == self.info["service"]), None)
        if not current:
            raise ValueError("找不到原网络服务，请切回原网络位置后重试")
        if current["previous"].get("ProxyAutoConfigURLString") == self.info["url"]:
            network("restore", **self.info)
            restored = next((s for s in services() if s["id"] == self.info["service"]), None)
            if not restored or restored["previous"].get("ProxyAutoConfigURLString") == self.info["url"]:
                raise RuntimeError("系统自动代理未还原，请在网络设置中检查后重试")
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        BACKUP.unlink(missing_ok=True)
        self.info = None
