import base64
import re
import secrets
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from . import google, sdk, vm
from .common import AVD, PCAP, note, run, read_json, save_json
from .capture import CA
from .touch import Touch


def adb(*args, **kw):
    return run(sdk.ADB, *args, env=sdk.environment(), **kw)


def devices():
    rows = []
    for path in AVD.glob("*.avd/vm.json"):
        cfg = read_json(path, {})
        if path.parent.is_symlink() or not cfg or cfg.get("name") != path.parent.stem:
            continue
        cfg.setdefault("engine", "qemu")
        meta = read_json(path.parent / "packetemu.json", {})
        rows.append(
            dict(
                **cfg,
                deviceId=cfg["serial"],
                version=sdk.VERSIONS.get(cfg["api"], str(cfg["api"])),
                auto=meta.get("auto", False),
                ca=meta.get("ca", False),
                app=meta.get("app"),
            )
        )
    return sorted(rows, key=lambda x: (-x["api"], x["name"]))


def info(name):
    for d in devices():
        if d["name"] == name:
            return d
    raise ValueError("未找到 PacketEmu 设备")


def update(name, **data):
    info(name)
    path = AVD / (name + ".avd") / "packetemu.json"
    save_json(path, {**read_json(path, {}), **data})


def delete_device(name, identity):
    """Only unlink an exact, stopped PacketEmu device. Never touch the shared image."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,27}", name):
        raise ValueError("设备名无效")
    path = vm.folder(name)
    with vm.creating:
        if path.is_symlink() or path.parent != AVD or (path / "vm.json").is_symlink():
            raise ValueError("设备目录无效")
        cfg = info(name)
        if not identity or cfg["serial"] != identity:
            raise ValueError("设备状态已变化，请重新确认删除")
        official = cfg["engine"] == "google"
        active = google.live(cfg) if official else vm.live(name)
        if active:
            raise ValueError("请先停止运行中的设备")
        disk = path / ("userdata-qemu.img.qcow2" if official else "data.img")
        if disk.exists() and run("/usr/sbin/lsof", "-t", "--", disk, strict=False, timeout=8):
            raise ValueError("数据盘仍在使用中，稍后重试")
        index = google.descriptor(cfg) if official else None
        retired = AVD / (".deleted-" + secrets.token_hex(12))
        path.rename(retired)
        try:
            if index:
                index.unlink(missing_ok=True)
        except OSError:
            retired.rename(path)
            raise
    shutil.rmtree(retired)
    return True


def serials():
    if not sdk.ADB.exists():
        return {}
    result = {}
    for d in devices():
        if d["engine"] == "google":
            if google.live(d):
                result[d["name"]] = google.serial(d)
        elif d["port"] and vm.live(d["name"]):
            result[d["name"]] = "127.0.0.1:" + str(d["port"])
    return result


def scan():
    active = serials()
    return [{**d, "serial": active.get(d["name"])} for d in devices()]


def create(name, key, model, auto=False, engine="qemu"):
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{0,27}", name):
        raise ValueError("设备名限 1–28 个英文字母、数字、连字符或下划线，首位须为字母或数字")
    profile = next((p for p in sdk.profiles() if p["id"] == model), None)
    if not profile:
        raise ValueError("请在列表中选择机型")
    if engine == "google":
        google.create(name, key, profile, auto)
    elif engine == "qemu":
        vm.create(name, key, profile, auto)
    else:
        raise ValueError("无效的引擎")
    return info(name)


def apk_info(path):
    from apkutils2 import APK

    file = Path(path)
    if file.suffix.lower() != ".apk" or not file.is_file():
        raise ValueError("请选择本地 APK 文件")
    with zipfile.ZipFile(file) as archive:
        abis = sorted(
            {n.split("/")[1] for n in archive.namelist() if n.startswith("lib/") and n.endswith(".so")}
        )
        if archive.getinfo("AndroidManifest.xml").file_size > 10 * 1024**2:
            raise ValueError("应用清单过大")
    manifest = APK(str(file)).get_manifest()
    package = manifest.get("@package")
    if not re.fullmatch(r"[a-zA-Z][\w.]*", package or ""):
        raise ValueError("无效包名")
    return dict(
        package=package,
        version=manifest.get("@android:versionName", ""),
        file=file.name,
        abi=abis,
        minimum=int(manifest.get("uses-sdk", {}).get("@android:minSdkVersion", 1)),
    )


class Device:
    def __init__(self, name):
        self.name = name
        self.serial = None
        self.proc = None
        self.lock = threading.RLock()
        self.raw = False
        self.routed = False
        self.touch = Touch()
        self.api = None
        self.display = None

    def connect(self):
        cfg = info(self.name)
        if cfg["engine"] == "google":
            google.verify(cfg)
            self.api = cfg["api"]
            self.serial = google.serial(cfg)
            return self
        if not cfg["port"] or not vm.live(self.name):
            raise RuntimeError("请先启动设备并等待开机完成")
        self.serial = "127.0.0.1:" + str(cfg["port"])
        self.api = cfg["api"]
        target = cfg["serial"]
        if self.shell("getprop", "ro.serialno", strict=False, timeout=10) != target:
            adb("connect", self.serial, timeout=10, strict=False)
            if self.shell("getprop", "ro.serialno", strict=False, timeout=10) != target:
                raise RuntimeError("设备尚未连接完成，请稍后重试")
        return self

    def command(self, *args, **kw):
        if not self.serial:
            raise ValueError("设备未连接")
        return adb("-s", self.serial, *args, **kw)

    def shell(self, *args, **kw):
        return self.command("shell", *args, **kw)

    def boot(self):
        with self.lock:
            cfg = info(self.name)
            if cfg["engine"] == "google":
                return self.boot_google()
            expected = cfg["serial"]
            proc, cfg = vm.start(self.name)
            if proc is not None:
                self.proc = proc
            self.serial = "127.0.0.1:" + str(cfg["port"])
            note(self.name + " 正在启动 QEMU，首次开机需初始化应用")
            deadline = time.monotonic() + 540
            while time.monotonic() < deadline and vm.live(self.name):
                try:
                    if self.shell("getprop", "sys.boot_completed", timeout=6, strict=False) == "1":
                        self.connect()
                        self.shell("settings", "put", "system", "screen_off_timeout", "1800000")
                        if self.api == 33:
                            from .arm64 import Display

                            self.shell("input", "keyevent", "224")
                            self.shell("wm", "dismiss-keyguard", strict=False)
                            self.shell("input", "keyevent", "3")
                            if self.display:
                                self.display.close()
                            self.display = Display(vm.folder(self.name), cfg, self.serial)
                            if not self.display.ready.wait(8):
                                self.display.close()
                                self.display = None
                                raise TimeoutError("Android 13 未能回传画面，请停止设备后重启")
                            note(self.name + " 已开机 · ARM64 硬件加速")
                            return self.serial
                        self.touch.send(self, "keyevent", "224")
                        self.touch.send(self, "keyevent", "82")
                        # MENU also opens Launcher edit mode when keyguard was already dismissed.
                        self.touch.send(self, "keyevent", "3")
                        note(self.name + " 已开机")
                        return self.serial
                    if self.shell("getprop", "ro.serialno", timeout=4, strict=False) != expected:
                        adb("connect", self.serial, timeout=5, strict=False)
                except RuntimeError:
                    pass
                time.sleep(2)
            raise RuntimeError("未完成启动，请检查设备日志")

    def boot_google(self):
        from .stream import Display

        cfg = read_json(vm.folder(self.name) / "vm.json", {})
        proc = google.start(cfg)
        if proc is not None:
            self.proc = proc
        self.serial = google.serial(cfg)
        self.api = cfg["api"]
        note(self.name + " 正在启动 Google 内核 · ARM64 硬件加速")
        end = time.monotonic() + 240
        while time.monotonic() < end and google.live(cfg):
            if self.shell("getprop", "sys.boot_completed", timeout=6, strict=False) == "1":
                google.verify(cfg)
                google.mark_initialized(cfg)
                self.shell("input", "keyevent", "224", strict=False)
                self.shell("wm", "dismiss-keyguard", strict=False)
                if self.display:
                    self.display.close()
                self.display = Display(cfg)
                if self.display.ready.wait(12):
                    note(self.name + " 已开机 · PacketEmu 共享内存显示")
                    return self.serial
                self.display.close()
                self.display = None
                raise RuntimeError("设备已开机，但画面连接失败。请在设备卡片重试打开窗口")
            time.sleep(1)
        raise RuntimeError("Google 内核启动未完成，请查看启动日志")

    def control(self, p):
        if p.get("phase") and self.display and hasattr(self.display, "contact"):
            return self.display.contact(p)
        if not self.touch.proc or self.touch.proc.poll() is not None:
            self.connect()
        key = p.get("key")
        if key in ("back", "home", "recent", "wake", "volumeup", "volumedown", "power"):
            return self.touch.send(
                self,
                "keyevent",
                str(
                    dict(back=4, home=3, recent=187, wake=224, volumeup=24, volumedown=25, power=26)[
                        key
                    ]
                ),
            )
        if key == "text":
            text = p.get("text")
            if not isinstance(text, str) or "\0" in text:
                raise ValueError("无法发送此文本")
            if not text:
                return
            raw = text.encode("utf-8")
            limit = 2048 if self.api == 23 else 16384
            if len(raw) > limit:
                raise ValueError(f"单次输入请控制在 {limit // 1024} KB 以内")
            # Never pass user text as an adb/shell argument or log it.
            return self.touch.send(self, "text", base64.b64encode(raw).decode("ascii"))
        buttons = {
            "enter": 66,
            "delete": 67,
            "deleteForward": 112,
            "tab": 61,
            "left": 21,
            "right": 22,
            "up": 19,
            "down": 20,
            "lineStart": 122,
            "lineEnd": 123,
            "pageUp": 92,
            "pageDown": 93,
            "selectAll": 29,
            "copy": 278,
            "cut": 277,
            "undo": 54,
        }
        if key in buttons:
            modifier = "4096" if key in ("selectAll", "undo") else "0"
            return self.touch.send(self, "button", str(buttons[key]), modifier)
        if self.display:
            bounds = self.display.dimensions
            # Drop a queued gesture from the previous orientation rather than hitting
            # another control after a rotation.
            if "landscape" in p and p["landscape"] != (bounds[0] > bounds[1]):
                return
        else:
            cfg = info(self.name)
            bounds = (cfg["width"], cfg["height"])

        def pos(point):
            return [
                str(round(min(1, max(0, float(f))) * (limit - 1))) for f, limit in zip(point, bounds)
            ]

        a, b = pos(p["a"]), pos(p["b"])
        if len(a) != 2 or len(b) != 2:
            raise ValueError("无效触控坐标")
        ms = min(3000, max(30, int(p["ms"])))
        if ms < 450 and all(abs(int(x) - int(y)) < 9 for x, y in zip(a, b)):
            return self.touch.send(self, "tap", *a)
        return self.touch.send(self, "swipe", *a, *b, str(ms))

    def install(self, path):
        pkg = apk_info(path)
        self.connect()
        device_abis = self.shell("getprop", "ro.product.cpu.abilist").split(",")
        if pkg["abi"] and not set(pkg["abi"]).intersection(device_abis):
            raise ValueError(
                "架构不匹配，APK 需要 " + ", ".join(pkg["abi"]) + "，设备支持 " + ", ".join(device_abis)
            )
        if int(self.shell("getprop", "ro.build.version.sdk")) < pkg["minimum"]:
            raise ValueError("APK 需要 API " + str(pkg["minimum"]) + " 或更高版本")
        # API 24 can hang at the final chunk of a streamed package session.
        # Let adb finish the file transfer before invoking Package Manager.
        result = self.command(
            "install", "--no-streaming", "-r", str(Path(path).absolute()), timeout=1500
        )
        if "Success" not in result:
            raise RuntimeError(result[-400:])
        update(self.name, app=pkg)
        note(self.name + " 已安装 " + pkg["package"] + " " + pkg["version"])
        return pkg

    def optimize(self):
        self.connect()
        cfg = info(self.name)
        pkg = (cfg.get("app") or {}).get("package", "")
        if cfg["api"] < 24 or not re.fullmatch(r"[A-Za-z][A-Za-z_0-9.]*", pkg):
            raise ValueError("预编译需要 Android 7.0 或更高版本和已安装应用")
        result = self.shell("cmd", "package", "compile", "-m", "speed", "-f", pkg, timeout=1200)
        if "Success" not in result:
            raise RuntimeError(result[-350:] or "预编译未完成")
        return True

    def launch(self):
        self.connect()
        app = info(self.name)["app"]
        pkg = app["package"] if app else ""
        if not re.fullmatch(r"[A-Za-z][A-Za-z_0-9.]*", pkg):
            raise ValueError("请先安装应用")
        result = self.shell(
            "am",
            "start",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-p",
            pkg,
            timeout=100,
        )
        if "Error:" in result or "Exception" in result:
            raise RuntimeError(result[-350:])
        return pkg

    def trust(self):
        self.connect()
        if not CA.exists():
            raise ValueError("请先启动抓包生成证书")
        api = int(self.shell("getprop", "ro.build.version.sdk"))
        if self.shell("getprop", "ro.debuggable") != "1":
            self.command("push", CA, "/sdcard/Download/PacketEmu.crt")
            self.shell("am", "start", "-a", "android.settings.SECURITY_SETTINGS")
            raise ValueError("证书已放入下载目录，请在设备安全设置中选择安装 CA 证书 → PacketEmu.crt")
        key = run("/usr/bin/openssl", "x509", "-in", CA, "-subject_hash_old", "-noout")
        if not re.fullmatch("[0-9a-f]{8}", key):
            raise RuntimeError("证书格式异常")
        folder = "/data/misc/keychain/cacerts-added" if api < 23 else "/data/misc/user/0/cacerts-added"
        target = folder + "/" + key + ".0"
        root = self.shell("id", "-u") == "0"
        try:
            if not root:
                self.command("root")
                self.command("wait-for-device", timeout=50)
            if self.shell("id", "-u") != "0":
                raise RuntimeError("请改用 AOSP 调试镜像或手动导入用户证书")
            self.shell("mkdir", "-p", folder)
            self.shell("chown", "system:system", folder)
            self.shell("chmod", "755", folder)
            old = self.shell("cat", target, strict=False)
            pem = CA.read_text().strip()
            if "BEGIN CERTIFICATE" in old and old.strip() != pem:
                raise RuntimeError("存在同名证书，为避免覆盖请手动安装")
            if old.strip() != pem:
                self.command("push", CA, target)
                self.shell("chmod", "644", target)
                self.shell("chown", "system:system", target)
                self.shell("restorecon", "-R", folder, strict=False)
            if self.shell("cat", target).strip().replace("\r", "") != pem:
                raise RuntimeError("用户 CA 写入失败")
        finally:
            if not root:
                self.command("unroot", strict=False)
                self.command("wait-for-device", timeout=50)
        update(self.name, ca=True)
        note(self.name + " 已安装用户级调试 CA，仅用于信任用户证书的应用")
        return True

    def route(self, port):
        self.connect()
        value = "10.0.2.2:" + str(int(port))
        prior = self.shell("settings", "get", "global", "http_proxy")
        if prior != value:
            update(self.name, prior=prior, assigned=value)
            self.shell("settings", "put", "global", "http_proxy", value)
            if self.shell("settings", "get", "global", "http_proxy") != value:
                raise RuntimeError("设备代理设置未生效")
        self.routed = True
        note(self.name + " 已接入 " + value)

    def detach(self):
        meta = read_json(AVD / (self.name + ".avd") / "packetemu.json", {})
        assigned = meta.get("assigned")
        if assigned:
            self.connect()
            if self.shell("settings", "get", "global", "http_proxy") == assigned:
                old = meta.get("prior", "null")
                if not re.fullmatch(r"[a-zA-Z0-9.\[\]_-]+:\d+", old):
                    old = ":0"
                self.shell("settings", "put", "global", "http_proxy", old)
                if old == ":0":
                    self.shell("settings", "delete", "global", "http_proxy")
                if self.api == 33:
                    # Android defers writing SettingsProvider updates. Let it
                    # persist the original proxy before QEMU stops the guest.
                    time.sleep(0.5)
            update(self.name, assigned=None, prior=None)
        self.routed = False

    def pcap(self, start=True):
        cfg = info(self.name)
        official = cfg["engine"] == "google"
        if start:
            self.connect()
            path = PCAP / (
                self.name + time.strftime("-%Y%m%d-%H%M%S-") + str(time.time_ns() % 1000000) + ".pcap"
            )
            if official:
                # Emulator opens a bare filename in its private console_out.
                # Rename the open inode to the common capture folder so it
                # remains available after the device is deleted.
                google.console(cfg, "network", "capture", "start", path.name)
                directory = vm.folder(self.name) / "console_out"
                source = directory / path.name
                try:
                    if directory.is_symlink() or source.is_symlink() or not source.is_file():
                        raise RuntimeError("Google 内核未能启动网络采集")
                    source.rename(path)
                except Exception:
                    google.console(cfg, "network", "capture", "stop")
                    raise
                self.raw = True
                return path
            vm.monitor(
                self.name,
                "object-add",
                {"qom-type": "filter-dump", "id": "capture", "netdev": "net", "file": str(path)},
            )
            self.raw = True
            return path
        if self.raw and official and google.live(cfg):
            google.console(cfg, "network", "capture", "stop")
        elif self.raw and not official and vm.live(self.name):
            vm.monitor(self.name, "object-del", {"id": "capture"})
        self.raw = False

    def stop(self):
        if self.display:
            self.display.close()
            self.display = None
        self.touch.close()
        cfg = info(self.name)
        if cfg["engine"] == "google":
            if google.live(cfg):
                if self.raw:
                    self.pcap(False)
                try:
                    self.detach()
                    self.connect()
                    self.shell("sync", timeout=10)
                except (RuntimeError, ValueError) as exc:
                    note(str(exc))
                google.stop(cfg, self.proc)
            self.serial = None
            self.proc = None
            self.routed = False
            return
        if not vm.live(self.name):
            return
        serial = "127.0.0.1:" + str(info(self.name)["port"])
        try:
            if self.raw:
                self.pcap(False)
            self.detach()
            self.connect()
            self.shell("sync", timeout=8, strict=False)
        except Exception as exc:
            note(str(exc))
        if serial:
            try:
                adb("disconnect", serial, timeout=3, strict=False)
            except RuntimeError:
                pass
        if vm.live(self.name):
            vm.monitor(self.name, "quit")
        for _ in range(70):
            if not vm.live(self.name):
                break
            time.sleep(0.1)
        if self.proc:
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                raise RuntimeError("设备未正常停止")
        if not vm.live(self.name):
            (vm.folder(self.name) / "ram").unlink(missing_ok=True)
        self.serial = None
        self.proc = None
