"""Android Emulator AVDs owned by PacketEmu, with their own persistent /data."""

import re
import secrets
import shutil
import socket
import subprocess
import time
from contextlib import ExitStack

from . import sdk, vm
from .common import AVD, ROOT, atomic, read_json, run, save_json


def descriptor(cfg):
    identity = cfg["serial"]
    if not re.fullmatch(r"PE_[a-zA-Z0-9_-]{1,28}_[a-f0-9]{12}", identity):
        raise ValueError("设备标识无效")
    return AVD / (identity + ".ini")


def write_descriptor(path, cfg):
    atomic(descriptor(cfg), f"avd.ini.encoding=UTF-8\npath={path}\ntarget=android-{cfg['api']}\n")


def create(name, key, model, auto):
    if not sdk.google_supported(key) or not sdk.has_system(key, "google"):
        raise ValueError("请先在 Android Emulator 仓库下载 ARM64 系统镜像")
    if not sdk.status()["emulator"]:
        raise ValueError("请安装 Android Emulator 组件")
    if shutil.disk_usage(ROOT).free < 4 * 1024**3:
        raise RuntimeError("新建虚拟设备需要至少 4 GB 可用空间")
    path = vm.folder(name)
    w, h = model["width"], model["height"]
    scale = min(1, 720 / min(w, h), 1600 / max(w, h))
    width, height = [max(240, round(v * scale / 8) * 8) for v in (w, h)]
    density = max(
        120, round(min(width, height) / (600 if "tablet" in model["name"].lower() else 360) * 10) * 16
    )
    api = int(re.match(r"android-(\d+)", key.split(";")[1])[1])
    cfg = dict(
        name=name,
        engine="google",
        api=api,
        key=key,
        abi="arm64-v8a",
        model=model["id"],
        width=width,
        height=height,
        dpi=density,
        serial=f"PE_{name}_{secrets.token_hex(6)}",
        port=0,
    )
    values = {
        "AvdId": cfg["serial"],
        "avd.ini.displayname": name,
        "avd.ini.encoding": "UTF-8",
        "image.sysdir.1": "/".join(key.split(";")) + "/",
        "tag.id": key.split(";")[2],
        "abi.type": "arm64-v8a",
        "PlayStore.enabled": "yes" if "playstore" in key else "no",
        "hw.device.name": model["id"],
        "hw.cpu.arch": "arm64",
        "hw.cpu.ncore": 4,
        "hw.ramSize": 3072,
        "vm.heapSize": 384,
        "hw.gpu.enabled": "yes",
        "hw.gpu.mode": "host",
        "hw.lcd.width": width,
        "hw.lcd.height": height,
        "hw.lcd.density": density,
        "skin.name": f"{width}x{height}",
        "skin.path": f"{width}x{height}",
        "showDeviceFrame": "no",
        "hw.keyboard": "yes",
        "hw.mainKeys": "no",
        "hw.camera.back": "none",
        "hw.camera.front": "none",
        "hw.audioInput": "no",
        "disk.dataPartition.size": "6G",
        "fastboot.forceColdBoot": "yes",
        "fastboot.forceFastBoot": "no",
    }
    with vm.creating:
        if path.exists():
            raise ValueError("设备名已存在")
        path.mkdir(mode=0o700)
        try:
            atomic(path / "config.ini", "".join(f"{k}={v}\n" for k, v in values.items()))
            write_descriptor(path, cfg)
            save_json(path / "packetemu.json", dict(auto=auto, ca=False))
            save_json(path / "vm.json", cfg)
        except Exception:
            descriptor(cfg).unlink(missing_ok=True)
            shutil.rmtree(path, ignore_errors=True)
            raise
    return cfg


def serial(cfg):
    return "emulator-" + str(cfg["port"])


def live(cfg):
    pid = cfg.get("pid")
    if not isinstance(pid, int) or pid <= 1 or not cfg.get("port"):
        return False
    try:
        cmd = run("/bin/ps", "-ww", "-p", str(pid), "-o", "command=", timeout=3, strict=False)
        return ("-avd " + cfg["serial"] + " ") in cmd + " " and str(sdk.CORE) in cmd
    except RuntimeError:
        return False


def console(cfg, *args):
    result = run(sdk.ADB, "-s", serial(cfg), "emu", *args, env=sdk.environment(), timeout=6)
    if result.startswith("KO:"):
        raise RuntimeError(result[:200])
    return result


def verify(cfg):
    if not live(cfg) or cfg["serial"] not in console(cfg, "avd", "name").splitlines():
        raise RuntimeError("未能核实 Android Emulator 实例，请检查启动日志")


def port_pair():
    for port in range(5554, 5682, 2):
        try:
            with ExitStack() as sockets:
                for p in (port, port + 1):
                    s = sockets.enter_context(socket.socket())
                    s.bind(("127.0.0.1", p))
                return port
        except OSError:
            continue
    raise RuntimeError("没有可用的 Android Emulator 端口")


def start(cfg):
    path = vm.folder(cfg["name"])
    if not sdk.status()["emulator"] or not sdk.has_system(cfg["key"], "google"):
        raise RuntimeError("需要补全 Android Emulator 和系统镜像")
    if not (path / "config.ini").is_file() or not sdk.google_supported(cfg["key"]):
        raise RuntimeError("缺少有效的 Android Emulator 设备配置")
    with vm.allocation:
        if live(cfg):
            return None
        # Never let Emulator seed a new writable image for an initialized AVD.
        for name in cfg.get("disks", []):
            disk = path / name
            if not disk.is_file() or not disk.stat().st_size:
                raise RuntimeError("设备数据盘缺失，已停止启动以避免覆盖数据")
        write_descriptor(path, cfg)
        log = ROOT / "logs" / (cfg["name"] + ".log")
        cfg["port"] = port_pair()
        # Launch only the privately installed hypervisor backend. No emulator
        # launcher, Qt device window, global SDK lookup or Android Studio.
        root = sdk.SDK / "emulator"
        (ROOT / "android").mkdir(mode=0o700, exist_ok=True)
        env = sdk.environment()
        env.update(
            ANDROID_EMULATOR_LAUNCHER_DIR=str(root),
            DYLD_LIBRARY_PATH=f"{root}/lib64:{root}/lib64/gles_angle",
        )
        with socket.socket() as private:
            private.bind(("127.0.0.1", 0))
            cfg["displayPort"] = private.getsockname()[1]
        cmd = [
            sdk.CORE,
            "-avd",
            cfg["serial"],
            "-port",
            str(cfg["port"]),
            "-no-window",
            "-no-snapshot",
            "-no-boot-anim",
            "-no-metrics",
            "-gpu",
            "host",
            "-accel",
            "on",
            "-grpc",
            str(cfg["displayPort"]),
            "-grpc-use-token",
        ]
        with log.open("wb") as out:
            proc = subprocess.Popen(
                cmd,
                env=env,
                cwd=path,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                start_new_session=True,
            )
        cfg["pid"] = proc.pid
        save_json(path / "vm.json", cfg)
        for _ in range(600):
            if proc.poll() is not None:
                raise RuntimeError(
                    "Android Emulator 启动失败，请查看设备日志 · "
                    + log.read_text(errors="replace")[-340:]
                )
            try:
                with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=0.25):
                    return proc
            except OSError:
                time.sleep(0.1)
        proc.terminate()
        raise RuntimeError("Android Emulator 未能开启控制端口，请查看设备日志")


def mark_initialized(cfg):
    path = vm.folder(cfg["name"])
    disks = [
        n
        for n in (
            "userdata-qemu.img",
            "userdata-qemu.img.qcow2",
            "encryptionkey.img",
            "encryptionkey.img.qcow2",
        )
        if (path / n).is_file() and (path / n).stat().st_size
    ]
    if "userdata-qemu.img" not in disks:
        raise RuntimeError("未找到 Android Emulator 独立数据盘")
    state = read_json(path / "vm.json", {})
    state["disks"] = disks
    save_json(path / "vm.json", state)


def stop(cfg, proc):
    if not live(cfg):
        return
    verify(cfg)
    try:
        console(cfg, "kill")
    except RuntimeError:
        if live(cfg):
            raise
    if proc:
        proc.wait(timeout=20)
    else:
        for _ in range(100):
            if not live(cfg):
                return
            time.sleep(0.2)
        raise RuntimeError("设备仍在保存数据，请稍后再试")
