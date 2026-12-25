"""Android packages live in PacketEmu's private directory, never in the user's SDK."""

import concurrent.futures
import hashlib
import os
import platform
import re
import shutil
import ssl
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
import certifi
from .common import ROOT, SDK, atomic, event, read_json, save_json, run, note

REPO = "https://dl.google.com/android/repository/"
SOURCES = {
    "repo": "repository2-3.xml",
    "aosp": "sys-img/android/sys-img2-3.xml",
    "google": "sys-img/google_apis/sys-img2-3.xml",
    "play": "sys-img/google_apis_playstore/sys-img2-3.xml",
}
ARCH = "aarch64" if platform.machine() == "arm64" else "x64"
ADB = SDK / "platform-tools/adb"
CORE = SDK / "emulator/qemu/darwin-aarch64/qemu-system-aarch64-headless"
ENGINE = Path(
    os.environ.get("PACKETEMU_ENGINE", str(Path(__file__).resolve().parents[3] / "Virtualization"))
)
CACHE = ROOT / "cache"
CACHE.mkdir(exist_ok=True)
TERMS = ROOT / "terms.json"
VERSIONS = dict(
    enumerate(
        [
            "2.3.3",
            "3.0",
            "3.1",
            "3.2",
            "4.0",
            "4.0.3",
            "4.1",
            "4.2",
            "4.3",
            "4.4",
            "4.4W",
            "5.0",
            "5.1",
            "6",
            "7.0",
            "7.1",
            "8.0",
            "8.1",
            "9",
            "10",
            "11",
            "12",
            "12L",
            "13",
            "14",
            "15",
            "16",
            "17",
            "18",
        ],
        10,
    )
)
catalog = {}
licenses = {}
install_lock = threading.Lock()
cache_lock = threading.Lock()
install_cancel = threading.Event()

API33 = "system-images;android-33;default;arm64-v8a"
SUPPORTED = {
    API33,
    "system-images;android-23;default;armeabi-v7a",
    "system-images;android-24;default;armeabi-v7a",
}


def environment():
    return {
        **os.environ,
        "ANDROID_HOME": str(SDK),
        "ANDROID_SDK_ROOT": str(SDK),
        "ANDROID_USER_HOME": str(ROOT / "android"),
        "ANDROID_EMULATOR_HOME": str(ROOT / "android"),
        "ANDROID_AVD_HOME": str(ROOT / "devices"),
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
    }


def status():
    return {
        "qemu": all(
            os.access(ENGINE / n, os.X_OK)
            for n in (
                "qemu-system-aarch64",
                "peinit",
                "qemu-system-arm",
                "dtc",
                "mke2fs",
                "resize2fs",
                "debugfs",
                "e2fsck",
            )
        ),
        "platform-tools": os.access(ADB, os.X_OK),
        "emulator": os.access(CORE, os.X_OK)
        and (SDK / "emulator/lib64/libgfxstream_backend.dylib").is_file(),
    }


def urlopen(url, offset=0, timeout=35):
    req = urllib.request.Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
    return urllib.request.urlopen(
        req, timeout=timeout, context=ssl.create_default_context(cafile=certifi.where())
    )


def source(name, refresh):
    cache = CACHE / (name + ".xml")
    if not refresh and cache.exists():
        try:
            return ET.parse(cache), False
        except (OSError, ET.ParseError):
            pass
    try:
        with urlopen(REPO + SOURCES[name], timeout=6) as resp:
            raw = resp.read(16 * 1024 * 1024)
        ET.fromstring(raw)
        atomic(cache, raw)
        return ET.parse(cache), False
    except Exception as err:
        if not cache.exists():
            raise
        note(f"{name} 使用上次的官方目录 · {err}")
    return ET.parse(cache), True


def package_dir(key):
    if (
        key.startswith("system-images;")
        and re.fullmatch(r"system-images;android-[\w.\-]+;[\w.\-]+;[\w.\-]+", key)
        and ".." not in key
    ):
        return SDK.joinpath(*key.split(";"))
    if key in ("platform-tools", "emulator"):
        return SDK / key
    raise ValueError("未知组件")


def parse(name, xml):
    for el in xml.findall("license"):
        licenses[el.get("id")] = el.text or ""
    rows = []
    for p in xml.findall("remotePackage"):
        key = p.get("path", "")
        image = key.startswith("system-images;")
        if not image and key not in ("platform-tools", "emulator"):
            continue
        if p.find("channelRef") is None or p.find("channelRef").get("ref") != "channel-0":
            continue
        if re.search(r"beta|preview|canary|alpha", key, re.I):
            continue
        arc = next(
            (
                a
                for a in p.findall("archives/archive")
                if a.findtext("host-os") in (None, "macosx") and a.findtext("host-arch") in (None, ARCH)
            ),
            None,
        )
        if arc is None:
            continue
        api = (
            int(re.match(r"\d+", p.findtext("type-details/api-level", "0"))[0])
            if re.match(r"\d+", p.findtext("type-details/api-level", "0"))
            else 0
        )
        abi = key.split(";")[-1] if image else ""
        url = urllib.parse.urljoin(REPO + SOURCES[name], arc.findtext("complete/url"))
        if not url.startswith(REPO):
            continue
        revision = ".".join(v.text for v in p.findall("revision/*") if v.text)
        title = p.findtext("display-name")
        rows.append(
            dict(
                key=key,
                title=title,
                image=image,
                api=api,
                version=VERSIONS.get(api, str(api)),
                abi=abi,
                flavor=key.split(";")[2] if image else "",
                source=name,
                rev=revision,
                license=p.find("uses-license").get("ref"),
                url=url,
                sha=arc.findtext("complete/checksum"),
                size=int(arc.findtext("complete/size")),
                compatible=key in SUPPORTED,
            )
        )
    return rows


def load(refresh=False):
    with cache_lock:
        if catalog and not refresh:
            return []
        updated = {}
        failures = []
        pool = concurrent.futures.ThreadPoolExecutor(4)
        jobs = {pool.submit(source, n, refresh): n for n in SOURCES}
        try:
            completed, pending = concurrent.futures.wait(jobs, timeout=9)
            for job in pending:
                failures.append(jobs[job])
            for job in completed:
                n = jobs[job]
                try:
                    data, cached = job.result()
                    rows = parse(n, data)
                    if cached or not rows:
                        failures.append(n)
                    if rows:
                        for key in [key for key, row in catalog.items() if row["source"] == n]:
                            del catalog[key]
                        updated.update({row["key"]: row for row in rows})
                except Exception as exc:
                    failures.append(n)
                    note(f"无法获取 {n} 目录 · {exc}")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        catalog.update(updated)
        if not catalog:
            raise RuntimeError("Google 暂时无法连接，已保留离线目录。")
        return failures


def stale():
    for key in SOURCES:
        try:
            if time.time() - (CACHE / (key + ".xml")).stat().st_mtime > 86400:
                return True
        except OSError:
            return True
    return False


def archive_path(key):
    package_dir(key)
    return ROOT / "downloads" / (key.replace(";", "-") + ".zip")


def image_rows():
    installed = set(local_images())
    with cache_lock:
        entries = list(catalog.values())
    rows = []
    for row in entries:
        if not row["image"]:
            continue
        key = row["key"]
        path = archive_path(key)
        rows.append(
            {
                **{
                    k: row[k]
                    for k in (
                        "key",
                        "api",
                        "version",
                        "title",
                        "flavor",
                        "source",
                        "abi",
                        "size",
                        "rev",
                        "compatible",
                    )
                },
                "installed": key in installed,
                "archive": str(path) if not row["compatible"] and path.is_file() else "",
            }
        )
    return sorted(
        rows,
        key=lambda r: (not r["compatible"], -r["api"], r["source"], r["flavor"], r["abi"], r["key"]),
    )


def directory(refresh=False):
    failures = load(refresh)
    return dict(items=image_rows(), failed=failures, stale=stale())


def google_supported(key):
    match = re.fullmatch(
        r"system-images;android-(\d+)(?:\.\d+|-ext\d+)?;(?:default|google_apis(?:_playstore)?(?:_ps16k)?);arm64-v8a",
        key,
    )
    return bool(match and int(match[1]) >= 30)


def has_system(key, engine="qemu"):
    path = package_dir(key)
    # Recent SDK images seed the writable partition from data/ on first boot.
    seed = "vendor.img" if engine == "google" else "userdata.img"
    return all(
        (path / item).is_file() and (path / item).stat().st_size > 0
        for item in ("kernel-ranchu", "ramdisk.img", "system.img", seed)
    )


def local_images(engine="qemu"):
    from .arm64 import ROOT_IMAGE

    if engine == "google":
        keys = (
            ";".join(p.relative_to(SDK).parts) for p in SDK.glob("system-images/android-*/*/arm64-v8a")
        )
        return sorted(
            (k for k in keys if google_supported(k) and has_system(k, "google")), reverse=True
        )
    return [
        key
        for key in sorted(SUPPORTED, reverse=True)
        if (key != API33 or ROOT_IMAGE.is_file()) and has_system(key)
    ]


def components():
    return [k for k, v in status().items() if not v and k == "platform-tools"]


def terms(keys):
    if not keys:
        return {}
    load()
    allowed = read_json(TERMS, {})
    result = {}
    for k in keys:
        if k not in catalog:
            raise ValueError(f"官方目录缺少 {k}，请刷新后重试")
        tag = catalog[k]["license"]
        if tag:
            body = licenses[tag]
            if not body or allowed.get(tag) != hashlib.sha256(body.encode()).hexdigest():
                result[tag] = body
    return result


def progress(label, n, total, phase):
    event("progress", dict(label=label, done=n, total=total, phase=phase))


def fetch(item):
    if not item["sha"] or not re.fullmatch("[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", item["sha"]):
        raise ValueError("缺少官方校验值")
    path = CACHE / (item["sha"] + ".part")
    title = item["title"]
    archive_only = item.get("image") and item.get("key") not in SUPPORTED and not item.get("extract")
    remaining = max(0, item["size"] - (path.stat().st_size if path.exists() else 0))
    required = remaining + (0 if archive_only else 2 * item["size"])
    if shutil.disk_usage(ROOT).free < required + 250_000_000:
        raise RuntimeError("可用磁盘空间不足，请腾出空间后重试")
    for attempt in range(3):
        start = path.stat().st_size if path.exists() else 0
        if item["size"] and start == item["size"]:
            break
        try:
            with urlopen(item["url"], start) as resp:
                if resp.status != 206:
                    start = 0
                elif not resp.headers.get("Content-Range", "").startswith(f"bytes {start}-"):
                    raise RuntimeError("断点下载范围不符")
                total = item["size"] or start + int(resp.headers.get("Content-Length", 0))
                with path.open("ab" if start else "wb") as out:
                    last = 0
                    while chunk := resp.read(256 * 1024):
                        if install_cancel.is_set():
                            raise InterruptedError("下载已暂停，可重新点击继续")
                        out.write(chunk)
                        if time.monotonic() - last > 0.35:
                            progress(title, out.tell(), total, "下载中")
                            last = time.monotonic()
                if total and path.stat().st_size != total:
                    raise OSError("下载中断")
            break
        except InterruptedError:
            raise
        except OSError as e:
            if isinstance(e, urllib.error.HTTPError) and e.code == 416:
                path.unlink(missing_ok=True)
            if attempt == 2:
                raise
            time.sleep(1 + attempt)
    progress(title, 1, 1, "校验并保存" if archive_only else "校验与安装")
    with path.open("rb") as f:
        if (
            hashlib.file_digest(f, "sha256" if len(item["sha"]) == 64 else "sha1").hexdigest()
            != item["sha"]
        ):
            path.unlink()
            raise RuntimeError("文件校验失败，已移除损坏的下载")
    return path


def unpack(item, path):
    key = item["key"]
    dest = package_dir(key)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        with zipfile.ZipFile(path) as z:
            if any(Path(n).is_absolute() or ".." in Path(n).parts for n in z.namelist()):
                raise ValueError("压缩包目录异常")
            if shutil.disk_usage(ROOT).free < sum(f.file_size for f in z.infolist()) + 100_000_000:
                raise RuntimeError("解压空间不足")
        run("/usr/bin/unzip", "-oq", path, "-d", tmp, timeout=600)
        check = {"platform-tools": "platform-tools/adb", "emulator": str(CORE.relative_to(SDK))}.get(
            key, "*/system.img"
        )
        marker = next(Path(tmp).glob(check), None)
        if not marker:
            raise RuntimeError("官方包中没有预期组件，请刷新目录后重试")
        incoming = Path(tmp) / marker.relative_to(tmp).parts[0]
        dest.parent.mkdir(parents=True, exist_ok=True)
        backup = Path(tmp) / ".previous"
        if dest.exists():
            dest.rename(backup)
        try:
            incoming.rename(dest)
        except Exception:
            if backup.exists():
                backup.rename(dest)
            raise


def install(keys, accept=False, engine="qemu"):
    if not keys:
        return status()
    if ARCH != "aarch64":
        raise ValueError("此版本仅支持 Apple 芯片 Mac")
    if engine not in ("google", "qemu"):
        raise ValueError("不支持的虚拟化引擎")
    for k in keys:
        package_dir(k)
        if k.startswith("system-images;") and engine == "google" and not google_supported(k):
            raise ValueError("请选择 Android Emulator 支持的 ARM64 镜像")
    if not install_lock.acquire(False):
        raise ValueError("已有下载正在进行")
    install_cancel.clear()
    try:
        needed = terms(keys)
        if needed:
            if not accept:
                raise PermissionError("需要确认 Android SDK 许可")
            ledger = read_json(TERMS, {})
            ledger.update({k: hashlib.sha256(v.encode()).hexdigest() for k, v in needed.items()})
            save_json(TERMS, ledger)
        for k in keys:
            if install_cancel.is_set():
                raise InterruptedError("下载已暂停")
            item = catalog[k]
            if item["image"] and k in local_images(engine):
                continue
            if not item["image"] and status().get(k):
                continue
            note("正在准备 " + item["title"])
            if k == API33 or (engine == "google" and item["image"]):
                from . import arm64

                if not has_system(k, engine):
                    saved = archive_path(k)
                    if saved.is_file() and saved.stat().st_size == item["size"]:
                        with saved.open("rb") as f:
                            digest = hashlib.file_digest(
                                f, "sha256" if len(item["sha"]) == 64 else "sha1"
                            ).hexdigest()
                        if digest != item["sha"]:
                            raise ValueError("官方存档校验失败")
                        unpack(item, saved)
                    else:
                        archive = fetch({**item, "extract": True})
                        unpack(item, archive)
                        archive.unlink(missing_ok=True)
                if engine == "qemu":
                    arm64.prepare()
                if not has_system(k, engine):
                    raise RuntimeError("系统镜像解压后不完整，请重新下载")
                continue
            archive = fetch(item)
            if item["image"] and k not in SUPPORTED:
                path = archive_path(k)
                path.parent.mkdir(mode=0o700, exist_ok=True)
                if path.exists():
                    raise ValueError("同名镜像已存在，未覆盖本地文件")
                archive.rename(path)
                note(item["title"] + " 已校验并保存原始 ZIP，仅供下载")
                continue
            unpack(item, archive)
            archive.unlink(missing_ok=True)
            note(item["title"] + " 已安装")
        return status()
    finally:
        event("progress", None)
        install_lock.release()


def profiles():
    return read_json(Path(__file__).with_name("models.json"), [])
