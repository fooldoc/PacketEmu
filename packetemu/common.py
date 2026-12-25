from pathlib import Path
import os
import subprocess
import json
import sys
import tempfile
import threading

ROOT = (
    Path(os.getenv("PACKETEMU_HOME", str(Path.home() / "Library/Application Support/PacketEmu")))
    .expanduser()
    .absolute()
)
SDK = Path(os.getenv("PACKETEMU_SDK", str(ROOT / "sdk"))).expanduser().absolute()
AVD, CERT, PCAP = ROOT / "devices", ROOT / "certificates", ROOT / "captures"
for p in (ROOT, SDK, AVD, CERT, PCAP, ROOT / "logs"):
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
os.chmod(CERT, 0o700)
write_lock = threading.Lock()


def send(data):
    with write_lock:
        print(json.dumps(data, ensure_ascii=True, separators=(",", ":")), flush=True)


def event(name, data):
    send({"event": name, "data": data})


def note(message):
    event("log", str(message))


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (ValueError, OSError):
        return default


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data if isinstance(data, bytes) else data.encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def save_json(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, indent=2))


def run(*args, timeout=25, env=None, strict=True, input=None):
    try:
        r = subprocess.run(
            list(map(str, args)),
            # stdin carries the desktop JSON protocol. adb shell otherwise consumes
            # unrelated control messages while forwarding input to Android.
            stdin=subprocess.DEVNULL if input is None else None,
            input=input,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(args[0]).name} 超时，请检查设备、网络和日志") from None
    if strict and r.returncode:
        raise RuntimeError(r.stdout.strip()[-650:] or f"{Path(args[0]).name} 返回 {r.returncode}")
    return r.stdout.strip()


def self_cmd(flag):
    return (
        [sys.executable, flag]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "packetemu", flag]
    )
