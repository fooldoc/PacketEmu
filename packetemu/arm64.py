"""Google SDK 33 kernel with an isolated, ARM64-only ReDroid guest filesystem."""

import fcntl
import gzip
import hashlib
import json
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from . import sdk
from .common import ROOT, SDK, atomic, note, run

RUNTIME = SDK / "packetemu" / "api33-arm64"
ROOT_IMAGE = RUNTIME / "redroid-13-arm64.img"
SHA = "7ae0e9111b77895cc932d126b75e9bf16af5f9bb881e3dae79163621e8b10cb3"
SIZE = 640472802
KERNEL = "cc047f90e4a9d761f8d0ef9396e1e9cf88bd7f8c201fb13bb709bc2290be2085"
MODULES = "d97353513f4a9990f920ec5ec118252b9ebc44552e7fa742bb2b223d8c6425b0"


def verify(path, digest):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("Android 13 组件与已验证版本不符，请重新下载或更新 PacketEmu")


def download():
    archive = sdk.CACHE / (SHA + ".part")

    # Do not put a registry credential on requests redirected to object storage.
    class Storage(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not newurl.startswith("https://"):
                raise ValueError("组件下载地址无效")
            new = super().redirect_request(req, fp, code, msg, headers, newurl)
            if new:
                new.remove_header("Authorization")
            return new

    for attempt in range(3):
        offset = archive.stat().st_size if archive.exists() else 0
        if offset == SIZE:
            break
        if offset > SIZE:
            archive.unlink()
            offset = 0
        try:
            with sdk.urlopen(
                "https://auth.docker.io/token?service=registry.docker.io&scope=repository:redroid/redroid:pull",
                timeout=20,
            ) as resp:
                token = json.load(resp)["token"]
            url = "https://registry.hub.docker.com/v2/redroid/redroid/blobs/sha256:" + SHA
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": "Bearer " + token,
                    "Range": f"bytes={offset}-",
                },
            )
            with urllib.request.build_opener(
                Storage(),
                urllib.request.HTTPSHandler(
                    context=sdk.ssl.create_default_context(cafile=sdk.certifi.where())
                ),
            ).open(req, timeout=45) as resp:
                append = resp.status == 206
                if append and not resp.headers.get("Content-Range", "").startswith(
                    f"bytes {offset}-"
                ):
                    raise ValueError("组件续传范围不符")
                with archive.open("ab" if append else "wb") as out:
                    while part := resp.read(1024 * 1024):
                        if sdk.install_cancel.is_set():
                            raise InterruptedError("下载已暂停")
                        out.write(part)
                        sdk.progress("ReDroid 13 · ARM64", out.tell(), SIZE, "下载组件")
            if archive.stat().st_size != SIZE:
                raise OSError("系统组件下载中断")
            break
        except InterruptedError:
            raise
        except OSError:
            if attempt == 2:
                raise RuntimeError("ReDroid 13 下载中断，请检查网络后继续") from None
    return archive


def raw_ramdisk(path):
    import lz4.block

    data = path.read_bytes()
    if data[:4] != b"\x02\x21\x4c\x18":
        raise ValueError("未知的 Android 13 启动盘格式")
    out = bytearray()
    i = 4
    while i < len(data):
        length = int.from_bytes(data[i : i + 4], "little")
        if length == 0x184C2102:
            i += 4
            continue
        i += 4
        if not length:
            break
        out.extend(lz4.block.decompress(data[i : i + length], uncompressed_size=8 << 20))
        i += length
    return bytes(out)


def prepare():
    if ROOT_IMAGE.exists():
        return
    if shutil.disk_usage(ROOT).free < 7 * 1024**3:
        raise RuntimeError("准备 Android 13 组件需要至少 7 GB 可用空间")
    RUNTIME.mkdir(parents=True, exist_ok=True)
    archive = download()
    sdk.progress("ReDroid 13 · ARM64", 1, 1, "校验与安装")
    try:
        verify(archive, SHA)
    except ValueError:
        archive.unlink(missing_ok=True)
        raise
    create_image(archive, ROOT_IMAGE)
    archive.unlink(missing_ok=True)
    note("Android 13 ARM64 运行环境已就绪")


def create_image(archive, dest):
    q = sdk.ENGINE
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        work = Path(td)
        batch = []
        syms = []
        hard = []

        def safe(s):
            if not s or not re.fullmatch(r"[-+a-zA-Z0-9:/=,#~ \.\[\]@_()!$%&{}*]+", s):
                raise ValueError(repr(s))
            return '"' + s + '"'

        def attr(t, k):
            perm = (0o120000 if t.issym() else 0o40000 if t.isdir() else 0o100000) | (t.mode & 0o7777)
            batch.append(f"sif {k} mode 0{perm:o}")
            if t.uid:
                batch.append(f"sif {k} uid {int(t.uid)}")
            if t.gid:
                batch.append(f"sif {k} gid {int(t.gid)}")

        with tarfile.open(archive, "r|gz", bufsize=1024 * 1024) as z:
            for i, t in enumerate(z):
                if sdk.install_cancel.is_set():
                    raise InterruptedError("安装已取消")
                name = t.name.removeprefix("./").rstrip("/")
                if name in ("", ".", "lost+found"):
                    continue
                if ".." in Path(name).parts or name.startswith("/"):
                    raise ValueError(name)
                k = safe("/" + name)
                if t.issym():
                    syms.append("symlink " + k + " " + safe(t.linkname))
                    continue
                if t.islnk():
                    hard.append("ln " + safe("/" + t.linkname) + " " + k)
                    continue
                if t.isdir():
                    batch.append("mkdir " + k)
                elif t.isfile():
                    with (work / str(i)).open("wb") as out:
                        shutil.copyfileobj(z.extractfile(t), out, 1024 * 1024)
                    if name == "system/etc/init/hw/init.zygote64.rc":
                        # Zygote needs the platform implementation for actual data-directory
                        # labels, not the container-specific implementation used by init.
                        rc = work / str(i)
                        lines = rc.read_text().splitlines(keepends=True)
                        if not lines[0].startswith("service zygote "):
                            raise ValueError("不匹配的系统启动配置")
                        lines.insert(1, "    setenv LD_LIBRARY_PATH /system/lib64/android-platform\n")
                        rc.write_text("".join(lines))
                    batch.append("write " + str(i) + " " + k)
                else:
                    raise ValueError(name)
                attr(t, k)
        # SDK r02: GPT super starts at sector 4096, logical system at 2048.
        # Verify both the kernel revision and the extracted AOSP library.
        src = sdk.package_dir(sdk.API33)
        verify(src / "kernel-ranchu", KERNEL)
        with (src / "system.img").open("rb") as disk, (work / "platform").open("wb") as raw:
            disk.seek((4096 + 2048) * 512)
            for _ in range(799):
                raw.write(disk.read(1024 * 1024))
        subprocess.run(
            [q / "debugfs", "-R", "dump /system/lib64/libselinux.so platform.so", "platform"],
            cwd=work,
            check=True,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
        )
        verify(
            work / "platform.so", "96bd1b0c040322d60cb7d23a28c4b5222452f67c95e49a4c36cff999299be4a3"
        )
        lib = "/system/lib64/android-platform"
        batch.extend(
            [
                "mkdir " + lib,
                "write platform.so " + lib + "/libselinux.so",
                "sif " + lib + "/libselinux.so mode 0100644",
            ]
        )
        sdk.progress("生成只读系统分区", 1, 1, "正在安装")
        (work / "batch").write_text("\n".join(batch + hard + syms) + "\n")
        subprocess.run(
            [
                q / "mke2fs",
                "-F",
                "-t",
                "ext4",
                "-q",
                "-O",
                "^orphan_file,^metadata_csum_seed",
                "root.fs",
                "3200M",
            ],
            cwd=work,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        with (work / "errors").open("wb") as err:
            subprocess.run(
                [q / "debugfs", "-w", "-f", work / "batch", "root.fs"],
                cwd=work,
                stdin=subprocess.DEVNULL,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=err,
            )
        if len((work / "errors").read_text().splitlines()) > 1:
            raise RuntimeError("创建 Android 13 系统分区失败")
        (work / "root.fs").rename(dest)


def initrd(src):
    verify(src / "ramdisk.img", MODULES)
    verify(src / "kernel-ranchu", KERNEL)
    b = raw_ramdisk(src / "ramdisk.img")
    i = 0
    files = {}
    while i < len(b):
        i = b.find(b"070701", i)
        if i < 0:
            break
        n = int(b[i + 94 : i + 102], 16)
        s = int(b[i + 54 : i + 62], 16)
        k = b[i + 110 : i + 109 + n].decode()
        i = (i + 110 + n + 3) & ~3
        if k.startswith("lib/modules/"):
            files[k.split("/")[-1]] = b[i : i + s]
        i += s
    deps = {
        s.split(":")[0].split("/")[-1]: [x.split("/")[-1] for x in s.split(":")[1].split()]
        for s in files["modules.dep"].decode().splitlines()
        if ":" in s
    }
    mods = []

    def mod(key):
        if key in mods or key not in files:
            return
        for v in deps.get(key, []):
            mod(v)
        mods.append(key)

    for name in [
        "virtio_mmio",
        "virtio_blk",
        "virtio_net",
        "virtio-rng",
        "virtio_input",
        "virtio_dma_buf",
        "system_heap",
        "virtio_console",
        "dummy_hcd",
        "rtc-test",
        "zram",
    ]:
        mod(name + ".ko")
    out = bytearray()

    def add(key, data, mode=0o100644, major=0, minor=0):
        h = [
            len(out) + 1,
            mode,
            0,
            0,
            1,
            0,
            len(data),
            0,
            0,
            major,
            minor,
            len(key) + 1,
            0,
        ]
        out.extend(b"070701" + b"".join(b"%08x" % n for n in h) + key.encode() + b"\0")
        out.extend(b"\0" * (-len(out) % 4))
        out.extend(data)
        out.extend(b"\0" * (-len(out) % 4))

    add("init", (sdk.ENGINE / "peinit").read_bytes(), 0o100755)
    add("dev", b"", 0o40755)
    add("dev/console", b"", 0o20600, 5, 1)
    # The stock r02 vendor BTF type IDs don't match the GKI build. Omit the optional
    # debugger metadata from unsigned modules, retaining their executable sections.
    for m in mods:
        add(m, files[m].replace(b".BTF\0", b".DBG\0"))
    add("load", "\n".join(mods).encode())
    add("TRAILER!!!", b"", 0)
    return gzip.compress(out, compresslevel=1)


def volume(path, size):
    run(
        sdk.ENGINE / "mke2fs",
        "-F",
        "-b",
        "4096",
        "-t",
        "ext4",
        "-q",
        "-O",
        "^orphan_file,^metadata_csum_seed,encrypt,verity",
        path,
        size,
        timeout=120,
    )


def start_options(path, cfg):
    source = sdk.package_dir(sdk.API33)
    if not ROOT_IMAGE.is_file():
        raise ValueError("请在镜像仓库安装 Android 13 ARM64 组件")
    if not (path / "data.img").is_file():
        raise ValueError("设备数据盘不存在")
    atomic(path / "initrd", initrd(source))
    dev = path / "dev.img"
    dev.unlink(missing_ok=True)
    volume(dev, "128M")
    serial = cfg["serial"]
    extra = (
        f"qemu=1 androidboot.hardware=redroid androidboot.serialno={serial} "
        f"androidboot.redroid_width={cfg['width']} androidboot.redroid_height={cfg['height']} "
        f"androidboot.redroid_dpi={cfg['dpi']} androidboot.redroid_gpu_mode=guest "
        "androidboot.redroid_fps=30 androidboot.use_memfd=1 "
        "androidboot.redroid_net_ndns=1 androidboot.redroid_net_dns1=10.0.2.3"
    )
    cmd = [
        sdk.ENGINE / "qemu-system-aarch64",
        "-name",
        cfg["name"],
        "-no-reboot",
        "-accel",
        "hvf",
        "-cpu",
        "host",
        "-machine",
        "virt,highmem=off,gic-version=3,its=off",
        "-smp",
        "4",
        "-m",
        "3072",
        "-nodefaults",
        "-display",
        "none",
        "-kernel",
        source / "kernel-ranchu",
        "-initrd",
        "initrd",
        "-append",
        f"console=ttyAMA0,115200 earlycon=pl011,0x09000000 loglevel=5 printk.devkmsg=on panic=-1 cma=32M androidboot.console=ttyAMA0 androidboot.hardware=redroid androidboot.serialno={serial} -- "
        + extra,
        "-serial",
        "file:boot.log",
        "-qmp",
        "unix:control,server=on,wait=off",
    ]
    for i, disk in enumerate([ROOT_IMAGE, "data.img", "dev.img"]):
        cmd += [
            "-drive",
            f"if=none,id=d{i},file={str(disk).replace(',', ',,')},format=raw"
            + (",readonly=on" if i == 0 else ""),
            "-device",
            f"virtio-blk-device,drive=d{i},bus=virtio-mmio-bus.{29 + i}",
        ]
    cmd += [
        "-device",
        "virtio-rng-device",
        "-device",
        "virtio-keyboard-device",
        "-device",
        "virtio-tablet-device",
    ]
    return cmd


class Display:
    """Read RGBA frames from a device-bound ADB pipe, independent of capture and input."""

    def __init__(self, path, cfg, serial):
        import threading

        self.width = cfg["width"]
        self.height = cfg["height"]
        self.dimensions = (self.width, self.height)
        self.serial = serial
        self.target = path / "frame.rgba"
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.proc = None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        import mmap

        self.target.unlink(missing_ok=True)
        while not self.closed.is_set():
            # screencap is already oriented in Android's current touch coordinate space.
            cmd = "while screencap; do sleep 0.016; done"
            with subprocess.Popen(
                [sdk.ADB, "-s", self.serial, "exec-out", cmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                env=sdk.environment(),
            ) as proc:
                self.proc = proc
                try:
                    with self.target.open(
                        "r+b" if self.target.exists() else "x+b", buffering=0
                    ) as out:
                        out.truncate(16 + self.width * self.height * 4)
                        with mmap.mmap(out.fileno(), 0) as frame:
                            self.copy_frames(proc.stdout, frame, out.fileno())
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                    self.proc = None
            self.closed.wait(0.7)

    def copy_frames(self, pipe, frame, fd):
        previous = None
        while not self.closed.is_set():
            header = pipe.read(16)
            if len(header) != 16:
                break
            w, h, fmt, _ = struct.unpack("<4I", header)
            if not (0 < w <= 4096 and 0 < h <= 4096 and fmt in (1, 2)):
                break
            data = pipe.read(w * h * 4)
            if len(data) != w * h * 4:
                break
            # Never stretch a landscape app into the boot-time portrait dimensions.
            size = (self.width, self.height)
            if (w > h) != (self.width > self.height):
                size = size[::-1]
            if (w, h) != size:
                from PIL import Image

                data = Image.frombytes("RGBA", (w, h), data).resize(size).tobytes()
            if data != previous or self.dimensions != (w, h):
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    # Publish the actual display dimensions with the pixels under one lock.
                    frame[:16] = header
                    frame[16:] = data
                    self.dimensions = (w, h)
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                previous = data
                self.ready.set()

    def close(self):
        self.closed.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()
        self.thread.join(timeout=2)
        self.target.unlink(missing_ok=True)
