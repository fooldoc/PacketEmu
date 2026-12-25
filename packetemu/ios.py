"""Apple CoreSimulator adapter. Device identity is always a UDID, never a name."""
import json
import os
from pathlib import Path
import plistlib
import re
import threading
import tempfile
import uuid

from .common import ROOT, read_json, run, save_json

SETTINGS = ROOT / "ios.json"


def find_developer():
    candidates = [
        os.getenv("DEVELOPER_DIR"), read_json(SETTINGS, {}).get("developer"),
        run("/usr/bin/xcode-select", "-p", strict=False), "/Applications/Xcode.app",
        Path.home() / "Applications/Xcode.app", Path.home() / "Downloads/Xcode.app",
    ]
    for item in candidates:
        if item:
            path = Path(item)
            if path.suffix == ".app":
                path /= "Contents/Developer"
            if (path / "usr/bin/simctl").is_file() and (path / "Applications/Simulator.app").is_dir():
                return path
    return None


def catalog(data):
    runtimes, devices = [], []
    for rt in data["runtimes"]:
        if not rt.get("isAvailable") or ".SimRuntime.iOS-" not in rt["identifier"]:
            continue
        types = [dict(id=t["identifier"], name=t["name"]) for t in rt.get("supportedDeviceTypes", [])
                 if t.get("productFamily") in ("iPhone", "iPad")]
        names = {t["id"]: t["name"] for t in types}
        runtimes.append(dict(id=rt["identifier"], name=rt["name"], types=types))
        for d in data["devices"].get(rt["identifier"], []):
            if d.get("isAvailable"):
                devices.append(dict(
                    id=d["udid"], name=d["name"], state=d["state"], version=rt["name"],
                    runtime=rt["identifier"], type=d.get("deviceTypeIdentifier", ""),
                    model=names.get(d.get("deviceTypeIdentifier"), "iOS"),
                ))
    return dict(runtimes=runtimes, devices=devices)


class Simulator:
    def __init__(self):
        self.developer = None
        self.lock = threading.RLock()

    def configure(self, path):
        dev = Path(path) / "Contents/Developer"
        if not (dev / "usr/bin/simctl").is_file():
            raise ValueError("请选择完整的 Xcode.app")
        run("/usr/bin/codesign", "--verify", "-R=anchor apple", dev / "Applications/Simulator.app")
        save_json(SETTINGS, {"developer": str(dev)})
        self.developer = dev

    def ctl(self, *args, timeout=40):
        if not self.developer:
            raise ValueError("请安装 Xcode 并选择 Xcode.app")
        env = dict(os.environ, DEVELOPER_DIR=str(self.developer))
        return run("/usr/bin/xcrun", "simctl", *args, env=env, timeout=timeout)

    def probe(self, udid, port, secure):
        # Run the iOS SDK's URLSession in this guest, not a Mac HTTP client.
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "Probe"
            run("/usr/bin/xcrun", "--sdk", "iphonesimulator", "clang",
                "-target", "arm64-apple-ios15.0-simulator", "-fobjc-arc", "-framework", "Foundation",
                Path(__file__).with_name("Probe.m"), "-o", binary,
                env=dict(os.environ, DEVELOPER_DIR=str(self.developer)), timeout=60)
            scheme = "https" if secure else "http"
            url = f"{scheme}://probe.packetemu.test/{uuid.uuid4().hex}"
            try:
                result = self.ctl("spawn", udid, binary, url, str(port), timeout=20)
                if "PacketEmu OK" not in result:
                    raise RuntimeError("未收到预期响应")
            except RuntimeError as error:
                hint = "请先在该模拟器安装调试证书" if secure else "请检查代理设置并重启测试应用"
                raise RuntimeError(f"模拟器 {scheme.upper()} 测试失败，{hint} · {error}") from None
            return url

    def list(self):
        if not self.developer:
            return dict(devices=[], runtimes=[], developer="")
        info = catalog(json.loads(self.ctl("list", "-j")))
        return dict(info, developer=str(self.developer))

    def device(self, udid):
        for row in self.list()["devices"]:
            if row["id"] == udid:
                return row
        raise ValueError("未找到该 iOS 设备，请刷新列表")

    def create(self, name, runtime, model):
        name = name.strip()
        if not name or len(name) > 64 or name.startswith("-") or re.search(r"[\x00-\x1f/]", name):
            raise ValueError("请填写有效的模拟器名称")
        info = self.list()
        if not any(r["id"] == runtime and any(t["id"] == model for t in r["types"])
                   for r in info["runtimes"]):
            raise ValueError("机型与 iOS 运行时不兼容")
        return self.ctl("create", name, model, runtime)

    def dispatch(self, op, p):
        with self.lock:
            if op == "iosConfigure":
                self.configure(p["path"])
                return self.list()
            if not self.developer:
                self.developer = find_developer()
            if op == "iosList":
                return self.list()
            if op == "iosCreate":
                return self.create(p["name"], p["runtime"], p["model"])
            udid = p["id"]
            device = self.device(udid)
            if op == "iosDevice":
                return device
            if op == "iosDelete":
                if device["state"] != "Shutdown" or p.get("name") != device["name"]:
                    raise ValueError("设备正在运行或名称已变化，请停止设备并刷新列表后重试")
                return self.ctl("delete", udid)
            if op == "iosBoot":
                if device["state"] == "Shutdown":
                    self.ctl("boot", udid)
                run("/usr/bin/open", "-a", self.developer / "Applications/Simulator.app",
                    "--args", "-CurrentDeviceUDID", udid)
                return self.ctl("bootstatus", udid, timeout=180)[-120:]
            if device["state"] != "Booted":
                raise ValueError("请先启动 iOS 模拟器")
            if op == "iosShutdown":
                return self.ctl("shutdown", udid)
            if op == "iosInstall":
                bundle = Path(p["path"])
                if bundle.suffix != ".app" or not (bundle / "Info.plist").is_file():
                    raise ValueError("请选择为 iOS Simulator 构建的 .app")
                meta = plistlib.loads((bundle / "Info.plist").read_bytes())
                if "iPhoneSimulator" not in meta.get("CFBundleSupportedPlatforms", []):
                    raise ValueError("仅支持为 iOS Simulator 编译的 .app 包")
                identifier = meta["CFBundleIdentifier"]
                self.ctl("install", udid, bundle, timeout=120)
                return identifier
            if op == "iosLaunch":
                if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]+", p["bundle"]):
                    raise ValueError("请填写应用的 Bundle ID")
                return self.ctl("launch", udid, p["bundle"])
            if op == "iosOpenURL":
                if not re.match(r"https?://[^/\s]+", p["url"]):
                    raise ValueError("请输入 HTTP 或 HTTPS 网址")
                return self.ctl("openurl", udid, p["url"])
            if op == "iosTrust":
                from .capture import CA
                if not CA.is_file():
                    raise ValueError("请先启动代理生成证书")
                return self.ctl("keychain", udid, "add-root-cert", CA)
            raise ValueError("未知 iOS 操作")
