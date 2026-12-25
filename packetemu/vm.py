"""Boot an AOSP image directly on an independent upstream QEMU virt board."""

import functools
import struct
import gzip
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
from . import sdk
from .common import ROOT, AVD, read_json, save_json, atomic, run

allocation = threading.Lock()
creating = threading.Lock()


def patch(plain, props, rc):
    out = bytearray()
    i = 0
    while plain[i : i + 6] in (b"070701", b"070702"):
        h = bytearray(plain[i : i + 110])
        size = int(h[54:62], 16)
        n = int(h[94:102], 16)
        name = plain[i + 110 : i + 110 + n - 1]
        key = name.decode().lstrip("./")
        i = (i + 110 + n + 3) & ~3
        data = plain[i : i + size]
        i = (i + size + 3) & ~3
        if key == "default.prop":
            data += props.encode()
        if key == "init.ranchu.rc":
            data += rc.encode()
        h[54:62] = b"%08x" % len(data)
        out.extend(h + name + b"\x00")
        out.extend(b"\x00" * (-len(out) % 4))
        out.extend(data)
        out.extend(b"\x00" * (-len(out) % 4))
        if name == b"TRAILER!!!":
            break
    return gzip.compress(bytes(out) + b"\x00" * (-len(out) % 512))


def folder(name):
    return AVD / (name + ".avd")


@functools.lru_cache(maxsize=128)
def monitor_lock(name):
    return threading.Lock()


def monitor(name, command, args=None):
    # Each QMP Unix socket serves only one client. Parallel scans and device
    # operations may query different guests, but must serialize on a given guest.
    with monitor_lock(name):
        return _monitor(name, command, args)


def _monitor(name, command, args):
    addr = str(folder(name) / "control")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect(addr)
        with sock.makefile("rb") as reader:
            if "QMP" not in json.loads(reader.readline()):
                raise ValueError("QMP 未就绪")
            for q in ({"execute": "qmp_capabilities"}, {"execute": command, "arguments": args or {}}):
                sock.sendall(json.dumps(q).encode() + b"\n")
                while True:
                    reply = json.loads(reader.readline())
                    if "error" in reply:
                        raise RuntimeError(reply["error"].get("desc", "QMP 请求失败"))
                    if "return" in reply:
                        result = reply["return"]
                        break
            return result


def live(name):
    try:
        return monitor(name, "query-name").get("name") == name
    except Exception:
        return False


def ethernet_v2():
    # Android M's Ethernet service expects IpConfigStore v2. This SDK build
    # lacks the dhcpcd_eth0 service, so use the guest-only slirp subnet.
    values = (
        2,
        "ipAssignment",
        "STATIC",
        "linkAddress",
        "10.0.2.15",
        24,
        "gateway",
        0,
        1,
        "10.0.2.2",
        "dns",
        "10.0.2.3",
        "proxySettings",
        "NONE",
        "id",
        0,
        "eos",
    )
    return b"".join(
        struct.pack(">I", v) if isinstance(v, int) else struct.pack(">H", len(v)) + v.encode("ascii")
        for v in values
    )


def configure_m_network(path):
    disk = path / "data.img"
    config = path / "ipconfig.txt"
    atomic(config, ethernet_v2())

    def edit(cmd):
        return run(sdk.ENGINE / "debugfs", "-w", "-R", cmd, disk)

    for folder in ("/misc", "/misc/ethernet"):
        edit("mkdir " + folder)
    dest = "/misc/ethernet/ipconfig.txt"
    if "Allocated inode" not in edit('write "' + str(config) + '" ' + dest):
        raise RuntimeError("Android 6 网络设置初始化失败")
    for key, value in (("uid", 1000), ("gid", 1000), ("mode", "0100660")):
        edit(f"set_inode_field {dest} {key} {value}")


def create(name, key, model, auto):
    if key not in sdk.SUPPORTED:
        raise ValueError("独立引擎尚未适配这个镜像")
    if not sdk.status()["qemu"]:
        raise RuntimeError("未找到应用内置的独立 QEMU 引擎")
    source = sdk.package_dir(key)
    if not all(
        (source / f).is_file() for f in ("kernel-ranchu", "system.img", "userdata.img", "ramdisk.img")
    ):
        raise RuntimeError("镜像不完整，请重新下载")
    path = folder(name)
    if len(os.fsencode(str(path / "control"))) >= 104:
        raise ValueError("设备名过长，请使用较短的名称")
    if shutil.disk_usage(ROOT).free < 5 * 1024**3:
        raise RuntimeError("创建独立设备需要至少 5 GB 可用空间")
    with creating:
        if path.exists():
            raise ValueError("设备名已存在")
        path.mkdir(mode=0o700)
        try:
            w, h = model["width"], model["height"]
            scale = min(1, 600 / min(w, h), 1152 / max(w, h))
            width, height = [max(240, round(i * scale / 4) * 4) for i in (w, h)]
            # Model aspect ratios are kept. Low resolutions keep software rendering responsive.
            density = max(
                120,
                round(min(width, height) / (600 if "tablet" in model["name"].lower() else 360) * 10)
                * 16,
            )
            cfg = dict(
                name=name,
                engine="qemu",
                key=key,
                model=model["id"],
                width=width,
                height=height,
                dpi=density,
                api=int(key.split(";")[1].split("-")[1]),
                abi=key.split(";")[-1],
                serial="PE" + secrets.token_hex(6),
                port=0,
            )
            q = sdk.ENGINE

            def clone(src, dst):
                if subprocess.run(
                    ["/bin/cp", "-c", src, dst], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                ).returncode:
                    shutil.copyfile(src, dst)
                dst.chmod(0o600)

            if key == sdk.API33:
                from . import arm64

                if not arm64.ROOT_IMAGE.is_file():
                    raise ValueError("请先下载安装 Android 13 ARM64 组件")
                arm64.volume(path / "data.img", "5G")
                save_json(path / "packetemu.json", dict(auto=auto, ca=False))
                save_json(path / "vm.json", cfg)
                return cfg
            # A per-guest copy advertises the virtio Ethernet adapter to Android's framework.
            # No writes go to the downloaded image, guest APK or system CA store.
            clone(source / "system.img", path / "system.img")
            perm = path / "ethernet.xml"
            atomic(perm, '<permissions><feature name="android.hardware.ethernet"/></permissions>')
            perm.chmod(0o644)
            meta = "/etc/permissions/android.hardware.ethernet.xml"
            result = run(q / "debugfs", "-w", "-R", f'write "{perm}" {meta}', path / "system.img")
            if "Allocated inode" not in result and "already exists" not in result:
                raise RuntimeError("虚拟网卡配置失败 · " + result[-200:])
            disk = path / "data.img"
            clone(source / "userdata.img", disk)
            if disk.stat().st_size < 3 * 1024**3:
                chk = subprocess.run(
                    [q / "e2fsck", "-fy", disk],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=120,
                )
                if chk.returncode not in (0, 1, 2):
                    raise RuntimeError("用户磁盘检查失败")
                run(q / "resize2fs", disk, "3G", timeout=100)
            if cfg["api"] == 23:
                configure_m_network(path)
            run(
                q / "mke2fs",
                "-F",
                "-q",
                "-t",
                "ext4",
                "-O",
                "^metadata_csum,^64bit",
                path / "cache.img",
                "128M",
            )
            save_json(path / "packetemu.json", dict(auto=auto, ca=False))
            save_json(path / "vm.json", cfg)
            return cfg
        except Exception:
            shutil.rmtree(path, ignore_errors=True)
            raise


def start(name):
    path = folder(name)
    cfg = read_json(path / "vm.json", {})
    q = sdk.ENGINE
    src = sdk.package_dir(cfg["key"])
    if cfg["key"] not in sdk.SUPPORTED or not (src / "kernel-ranchu").is_file():
        raise RuntimeError("请补全这个设备使用的系统镜像")
    if live(name):
        return None, cfg
    if not (path / "data.img").is_file() or (path / "data.img").stat().st_size == 0:
        raise RuntimeError("设备数据盘缺失，已停止启动以避免覆盖数据")
    if cfg["key"] == sdk.API33:
        from . import arm64

        return launch(name, path, cfg, arm64.start_options(path, cfg))
    props = f"""
service.adb.tcp.port=5555
ro.hardware.gralloc=default
ro.sf.lcd_density={cfg["dpi"]}
ro.config.low_ram=false
persist.sys.timezone=Asia/Shanghai
debug.sf.nobootanimation=1
dalvik.vm.heapsize=384m
dalvik.vm.heapgrowthlimit=192m
dalvik.vm.heapstartsize=8m
dalvik.vm.dex2oat-filter=interpret-only
"""
    initrd = patch(
        gzip.decompress((src / "ramdisk.img").read_bytes()), props, "\non boot\n    start adbd\n"
    )
    atomic(path / "initrd", initrd)
    cmd = [
        q / "qemu-system-arm",
        "-cpu",
        "cortex-a15",
        "-accel",
        "tcg,thread=multi",
        "-m",
        "1536",
        "-smp",
        "3",
        "-no-reboot",
        "-nodefaults",
        "-display",
        "none",
        "-L",
        q,
    ]
    hw = "virt,highmem=off,gic-version=2,its=off"
    subprocess.run(
        [*cmd, "-machine", hw + ",dumpdtb=virt.dtb", "-nic", "none"],
        cwd=path,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=20,
    )
    dts = run(q / "dtc", "-q", "-I", "dtb", "-O", "dts", path / "virt.dtb")
    w, h = cfg["width"], cfg["height"]
    dts = dts.replace("/dts-v1/;", "/dts-v1/;\n/memreserve/ 0x9f000000 0x1000000;")
    dts = dts.replace(
        "psci {",
        f"""framebuffer@9f000000 {{
      compatible = "simple-framebuffer";
      reg = <0 0x9f000000 0 0x1000000>;
      width = <{w}>; height = <{h}>; stride = <{w * 2}>;
      format = "r5g6b5"; status = "okay";
    }};
    psci {{""",
    )
    atomic(path / "virt.dts", dts)
    run(q / "dtc", "-q", "-I", "dts", "-O", "dtb", "-o", path / "pe.dtb", path / "virt.dts")
    if shutil.disk_usage(ROOT).free < 2 * 1024**3:
        raise RuntimeError("磁盘空间不足，请保留至少 2 GB 的可用空间")
    (path / "ram").unlink(missing_ok=True)
    cmd += [
        "-name",
        name,
        "-machine",
        hw + ",memory-backend=guestRam",
        "-object",
        "memory-backend-file,id=guestRam,size=1536M,mem-path=ram,share=on",
        "-dtb",
        "pe.dtb",
        "-kernel",
        src / "kernel-ranchu",
        "-initrd",
        "initrd",
        "-serial",
        "file:boot.log",
        "-qmp",
        "unix:control,server=on,wait=off",
        "-append",
        "mem=1520M console=ttyAMA0,115200 androidboot.hardware=ranchu qemu=1 qemu.gles=0 "
        "android.bootanim=0 androidboot.serialno=" + cfg["serial"] + " panic=1 loglevel=4",
    ]
    for i, disk in enumerate(["data.img", "cache.img", "system.img"]):
        cmd += [
            "-drive",
            f"if=none,id=d{i},file={disk},format=raw" + (",read-only=on" if i == 2 else ""),
            "-device",
            f"virtio-blk-device,drive=d{i}",
        ]
    return launch(name, path, cfg, cmd)


def launch(name, path, cfg, cmd):
    with allocation:
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            cfg["port"] = free.getsockname()[1]
        save_json(path / "vm.json", cfg)
        cmd += [
            "-netdev",
            f"user,id=net,hostfwd=tcp:127.0.0.1:{cfg['port']}-:5555",
            "-device",
            "virtio-net-device,netdev=net",
        ]
        logfile = ROOT / "logs" / (name + ".log")
        with logfile.open("wb") as log:
            proc = subprocess.Popen(
                cmd,
                cwd=path,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                env=sdk.environment(),
                start_new_session=True,
            )
        cfg["pid"] = proc.pid
        save_json(path / "vm.json", cfg)
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError(logfile.read_text(errors="replace")[-500:] or "独立引擎未能启动")
            if live(name):
                return proc, cfg
            time.sleep(0.08)
        proc.terminate()
        raise RuntimeError("QEMU 控制通道未能启动")
