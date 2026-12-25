"""Structured stdin/stdout bridge. No HTTP control port or remote web content."""

import concurrent.futures
import os
import sys
import socket
import json
import threading
import subprocess
import shutil
from pathlib import Path
from .common import ROOT, AVD, event, note, send, save_json, read_json
from . import sdk, android, vm, rules, ios, pac
from .capture import History, Proxy, CA
from .export import curl_command, detail
from .packets import Packets, interfaces

SYSTEM_SOURCE = "系统代理 · Mac 与模拟器"
PREFS = ROOT / "preferences.json"
DEFAULTS = dict(port=8899, socks=0, auto=True)


class Service:
    def __init__(self):
        self.ios = ios.Simulator()
        self.routing = pac.Routing()
        if self.routing.info:
            try:
                self.routing.stop()
            except Exception as exc:
                note("自动代理仍需还原 · " + str(exc))
        self.history = History()
        self.proxy = Proxy(self.history)
        self.raw = Packets(self.history)
        self.devices = {}
        self.routes = {}
        self.raw_device = None
        self.settings = {**DEFAULTS, **read_json(PREFS, {})}
        self.lock = threading.RLock()
        self.stopping = False

    def device(self, name):
        android.info(name)
        return self.devices.setdefault(name, android.Device(name))

    def proxy_start(self, name=None):
        with self.lock:
            if self.stopping:
                raise ValueError("应用正在退出")
            state = self.proxy.start(self.settings["port"], self.settings["socks"])
            if name:
                d = self.device(name)
                self.source_proxy(name)
                try:
                    d.route(self.routes[name].port)
                except Exception:
                    self.routes.pop(name).stop()
                    raise
            return state

    def source_proxy(self, source):
        if source not in self.routes or not self.routes[source].state()["active"]:
            child = Proxy(self.history, source)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            child.start(port)
            self.routes[source] = child
        return self.routes[source]

    def start_route(self, p, global_capture=False):
        if p.get("confirmed") is not True:
            raise ValueError("请确认系统代理变更")
        with self.lock:
            if self.routing.info:
                raise ValueError("请先还原已启用的系统代理")
            self.proxy_start()
            child = self.source_proxy(SYSTEM_SOURCE)
            try:
                route = self.routing.start(p.get("id", ""), p.get("service"), p.get("hosts", ""),
                                           child.port, global_capture=global_capture)
            except Exception:
                if not self.routing.info:
                    self.routes.pop(SYSTEM_SOURCE).stop()
                raise
            # If either proxy dies, the system must not keep using its dead port.
            threading.Thread(target=self.watch_route, args=(self.proxy.worker, child, child.worker,
                             self.routing.session), daemon=True).start()
            return route

    def watch_route(self, main, child, worker, session):
        while main.poll() is None and session.poll() is None:
            try:
                worker.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                pass
        with self.lock:
            if child is self.routes.get(SYSTEM_SOURCE) and self.routing.info:
                try:
                    self.stop_route()
                    event("systemRoute", None)
                    event("notice", "代理进程已退出，已还原系统代理")
                except Exception as exc:
                    event("notice", "系统代理还原失败 · " + str(exc))

    def stop_route(self):
        with self.lock:
            self.routing.stop()
            child = self.routes.pop(SYSTEM_SOURCE, None)
            if child:
                child.stop()

    def proxy_stop(self):
        with self.lock:
            try:
                self.routing.stop()
            except Exception as exc:
                if not self.stopping:
                    raise
                note("自动代理仍需还原 · " + str(exc))
            for d in list(self.devices.values()):
                if d.routed:
                    try:
                        d.detach()
                    except Exception as e:
                        note("设备断开，重连后将还原代理 · " + str(e))
            for child in self.routes.values():
                child.stop()
            self.routes.clear()
            return self.proxy.stop()

    def end_filter(self):
        if self.raw_device:
            try:
                self.raw_device.pcap(False)
            except Exception as exc:
                note(str(exc))
            self.raw_device = None

    def stop_raw(self):
        self.end_filter()
        return self.raw.stop()

    def restore(self, d):
        try:
            with self.lock:
                if d.name not in self.routes and not d.routed:
                    d.detach()
        except Exception as exc:
            note("等待代理还原 · " + str(exc))
        finally:
            d.restoring = False

    def dispatch(self, action, p):
        if action == "state":
            return dict(
                sdk=sdk.status(),
                supported=sorted(sdk.SUPPORTED, reverse=True),
                missing=sdk.components(),
                devices=self.dispatch("scan", {}),
                settings=self.settings,
                rules=rules.load(),
                iosAvailable=bool(self.ios.developer),
                iosRoute=self.routing.status(),
                proxy=self.proxy.state(),
                raw=self.raw.state(),
                interfaces=interfaces(),
                images=sdk.local_images(),
                googleImages=sdk.local_images("google"),
                folder=str(ROOT),
                free=shutil.disk_usage(ROOT).free,
            )
        if action == "scan":
            rows = android.scan()
            for row in rows:
                d = self.device(row["name"])
                child = self.routes.get(d.name)
                row["routed"] = bool(row["serial"] and child and child.state()["active"] and d.routed)
                row["proxyPort"] = child.port if row["routed"] else None
                meta = read_json(AVD / (d.name + ".avd") / "packetemu.json", {})
                if (
                    row["serial"]
                    and meta.get("assigned")
                    and not child
                    and not d.routed
                    and not self.proxy.state()["active"]
                ):
                    if not getattr(d, "restoring", False):
                        d.restoring = True
                        threading.Thread(target=self.restore, args=(d,), daemon=True).start()
            return rows
        if action == "globalCapture":
            if p.get("enabled") is True:
                return self.start_route(p, global_capture=True)
            if p.get("enabled") is False:
                self.stop_route()
                return
            raise ValueError("请选择是否开启全局抓包")
        if action.startswith("ios"):
            source = "iOS · " + p.get("id", "")
            if action == "iosServices":
                return [{k: s[k] for k in ("id", "name", "primary")} for s in pac.services()]
            if action == "iosDisconnect":
                return self.stop_route()
            if action in ("iosProxy", "iosProbe", "iosRoute"):
                if self.ios.dispatch("iosDevice", p)["state"] != "Booted":
                    raise ValueError("请先启动模拟器")
                if action == "iosRoute":
                    return self.start_route(p)
                with self.lock:
                    self.proxy_start()
                    if action == "iosProbe" and p.get("system"):
                        if not self.routing.info or not self.routing.server:
                            raise ValueError("请先启用系统代理")
                        port = 0  # Exercise the system PAC, never force the proxy in this test.
                    else:
                        port = self.source_proxy(source).port
                if action == "iosProbe":
                    return self.ios.probe(p["id"], port, p.get("secure", False))
                return port
            if action == "iosTrust":
                self.proxy_start()
            if action in ("iosShutdown", "iosDelete"):
                with self.lock:
                    if self.routing.info and self.routing.info["id"] == p["id"]:
                        self.stop_route()
            result = self.ios.dispatch(action, p)
            if action in ("iosShutdown", "iosDelete"):
                with self.lock:
                    if source in self.routes:
                        self.routes.pop(source).stop()
            return result
        if action == "settings":
            if self.proxy.state()["active"]:
                raise RuntimeError("修改端口前请先停止代理")
            port, socks = int(p["port"]), int(p["socks"])
            if not 1024 <= port <= 65535 or (socks and not 1024 <= socks <= 65535) or socks == port:
                raise ValueError("请检查端口号")
            self.settings = dict(port=port, socks=socks, auto=bool(p["auto"]))
            save_json(PREFS, self.settings)
            return self.settings
        if action == "input":
            d = self.device(p["name"])
            with d.lock:
                return d.control(p)
        if action == "profiles":
            return sdk.profiles()
        if action == "catalog":
            return sdk.directory(p.get("refresh", False))
        if action == "terms":
            return sdk.terms(p["keys"])
        if action == "install":
            return sdk.install(p["keys"], p.get("accept", False), p.get("engine", "qemu"))
        if action == "cancel":
            return sdk.install_cancel.set()
        if action == "create":
            return android.create(**p)
        if action == "deleteDevice":
            d = self.device(p["name"])
            with d.lock:
                if (d.proc is not None and d.proc.poll() is None) or d is self.raw_device:
                    raise ValueError("请先停止运行中的设备")
                result = android.delete_device(d.name, p.get("deviceId"))
                d.touch.close()
                self.devices.pop(d.name, None)
                return result
        if action == "ensureDisplay":
            d = self.device(p["name"])
            with d.lock:
                cfg = android.info(d.name)
                if cfg["engine"] == "google" and (not d.display or not d.display.thread.is_alive()):
                    d.connect()
                    d.boot_google()
                elif cfg["engine"] == "qemu" and cfg["api"] == 33 and not d.display:
                    d.connect()
                    d.boot()
            return True
        if action == "apk":
            return android.apk_info(p["path"])
        if action == "autostart":
            return android.update(p["name"], auto=bool(p["value"]))
        if action in (
            "boot",
            "stop",
            "launch",
            "installApk",
            "attach",
            "detach",
            "trust",
            "optimize",
        ):
            d = self.device(p["name"])
            if action == "boot":
                serial = d.boot()
                if android.info(d.name)["auto"]:
                    try:
                        self.proxy_start(d.name)
                    except Exception as exc:
                        event("notice", "已开机，自动抓包失败 · " + str(exc))
                return serial
            if action == "detach":
                d.detach()
                child = self.routes.pop(d.name, None)
                if child:
                    child.stop()
                return None
            if action == "stop":
                if d is self.raw_device:
                    self.stop_raw()
                try:
                    return d.stop()
                finally:
                    child = self.routes.pop(d.name, None)
                    if child:
                        child.stop()
            if action == "attach":
                return self.proxy_start(d.name)
            if action == "optimize":
                return d.optimize()
            if action == "installApk":
                return d.install(p["path"])
            if action == "trust":
                self.proxy_start()
                return d.trust()
            return d.launch()
        if action == "start":
            return self.proxy_start(p.get("name"))
        if action == "stopProxy":
            return self.proxy_stop()
        if action == "clear":
            return self.history.clear()
        if action == "searchContent":
            return self.history.search(p["query"], p["ids"])
        if action == "saveRules":
            with self.lock:
                return rules.save(p["config"])
        if action == "resumeBreak":
            rules.validate_edit(p.get("edit", {}))
            with self.lock:
                proxies = [self.proxy, *self.routes.values()]
            if not any(proxy.resume(p) for proxy in proxies):
                raise ValueError("该断点已结束")
            return True
        if action == "repeat":
            source = self.history.get(p["id"]).get("source")
            return self.routes.get(source, self.proxy).repeat(p["id"])
        if action == "detail":
            return detail(self.history.get(p["id"]))
        if action == "curl":
            return curl_command(self.history.get(p["id"]))
        if action == "replay":
            return self.proxy.replay(**p)
        if action == "rawStart":
            if self.raw.state()["active"]:
                raise ValueError("已有 PCAP 会话")
            if p["source"] == "android":
                d = self.device(p["name"])
                path = d.pcap()
                self.raw_device = d
                self.raw.on_limit = self.end_filter
                try:
                    return self.raw.start("android", path=path)
                except Exception:
                    self.end_filter()
                    raise
            if p["source"] == "mac":
                return self.raw.start("mac", p["interface"], p["filter"])
            if p["source"] == "file":
                path = Path(p["path"])
                if path.suffix.lower() not in (".pcap", ".pcapng", ".cap") or not path.is_file():
                    raise ValueError("请选择 PCAP 文件")
                return self.raw.start("file", path=path)
        if action == "rawStop":
            return self.stop_raw()
        if action == "certificate":
            if not CA.exists():
                self.proxy_start()
            return str(CA)
        if action == "logs":
            path = ROOT / "logs" / (android.info(p["name"])["name"] + ".log")
            boot = vm.folder(p["name"]) / "boot.log"
            if not path.exists() and not boot.exists():
                return "暂无启动记录"
            if boot.exists() and (not path.exists() or path.stat().st_size == 0):
                path = boot
            with path.open("rb") as f:
                f.seek(max(0, path.stat().st_size - 18000))
                return f.read().decode(errors="replace")
        raise ValueError("不支持的操作")

    def request(self, msg):
        i = msg.get("id")
        try:
            result = self.dispatch(msg["action"], msg.get("p") or {})
            send({"id": i, "value": result})
        except Exception as exc:
            send({"id": i, "error": str(exc)[:900] or type(exc).__name__})

    def close(self):
        self.stopping = True
        sdk.install_cancel.set()
        # Restore Mac networking before lengthy guest shutdowns.
        try:
            self.stop_route()
        except Exception as exc:
            note("系统代理将在退出前重试还原 · " + str(exc))
        self.stop_raw()
        started = [
            d for d in list(self.devices.values()) if d.proc is not None and d.proc.poll() is None
        ]
        if started:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                for f in [pool.submit(d.stop) for d in started]:
                    try:
                        f.result(timeout=20)
                    except Exception as exc:
                        note(str(exc))
        for d in list(self.devices.values()):
            d.touch.close()
        self.proxy_stop()


def main():
    svc = Service()
    pool = concurrent.futures.ThreadPoolExecutor(8)
    # A lock alone does not guarantee submission order. Queue clicks and
    # keystrokes together per guest so a fast Return cannot overtake text.
    inputs = {}
    try:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
                if msg.get("action") == "quit":
                    break
                if msg.get("action") == "input":
                    name = (msg.get("p") or {}).get("name")
                    if not isinstance(name, str):
                        send({"id": msg.get("id"), "error": "未指定输入设备"})
                        continue
                    if name not in inputs:
                        try:
                            android.info(name)
                        except ValueError as exc:
                            send({"id": msg.get("id"), "error": str(exc)})
                            continue
                        inputs[name] = concurrent.futures.ThreadPoolExecutor(1)
                    inputs[name].submit(svc.request, msg)
                else:
                    pool.submit(svc.request, msg)
            except ValueError:
                continue
    finally:
        for queue in inputs.values():
            queue.shutdown(wait=True, cancel_futures=True)
        pool.shutdown(wait=False, cancel_futures=True)
        svc.close()
        os._exit(0)
