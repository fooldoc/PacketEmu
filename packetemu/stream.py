"""Local, authenticated Android Emulator framebuffer -> PacketEmu macOS surface."""

import fcntl
import mmap
import os
import re
import struct
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

# Subprocesses exec external tools immediately. gRPC's at-fork hooks can
# otherwise write diagnostic bytes into ADB's shell and binary streams.
os.environ["GRPC_ENABLE_FORK_SUPPORT"] = "0"
import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from PIL import Image as Bitmap

from . import google, vm, sdk
from .common import note, run


def schema():
    # Minimal wire-compatible subset of lib/emulator_controller.proto from
    # Google's SDK. The app needs neither protoc nor the Studio client.
    file = descriptor_pb2.FileDescriptorProto(name="packetemu.proto", syntax="proto3")

    def message(name, fields):
        record = file.message_type.add(name=name)
        for field, number, kind in fields:
            desc = record.field.add(name=field, number=number, label=3 if field == "touches" else 1)
            if isinstance(kind, int):
                desc.type = kind
            else:
                desc.type = 11
                desc.type_name = kind

    message("Transport", [("channel", 1, 13), ("handle", 2, 9)])
    message("Rotation", [("rotation", 1, 13)])
    message(
        "Format",
        [
            ("format", 1, 13),
            ("rotation", 2, "Rotation"),
            ("width", 3, 13),
            ("height", 4, 13),
            ("transport", 6, "Transport"),
        ],
    )
    message("Point", [("x", 1, 5), ("y", 2, 5), ("identifier", 3, 5), ("pressure", 4, 5)])
    message("Contact", [("touches", 1, "Point")])
    message("Image", [("format", 1, "Format"), ("image", 4, 12), ("seq", 5, 13)])
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return [
        message_factory.GetMessageClass(pool.FindMessageTypeByName(k))
        for k in ("Format", "Image", "Contact")
    ]


Format, Image, Contact = schema()


def endpoint(cfg):
    # Only consume the SDK discovery record for our child, never search other AVDs.
    pid = cfg["pid"]
    file = Path.home() / f"Library/Caches/TemporaryItems/avd/running/pid_{pid}.ini"
    if not google.live(cfg) or file.is_symlink():
        raise RuntimeError("设备已停止")
    fields = dict(line.split("=", 1) for line in file.read_text().splitlines() if "=" in line)
    if (
        fields.get("avd.id") != cfg["serial"]
        or fields.get("avd.dir") != str(vm.folder(cfg["name"]))
        or fields.get("grpc.port") != str(cfg["displayPort"])
        or not fields.get("grpc.token")
    ):
        raise ValueError("设备显示通道核验失败")
    return "127.0.0.1:" + str(cfg["displayPort"]), (
        ("authorization", "Bearer " + fields["grpc.token"]),
    )


class Display:
    def __init__(self, cfg):
        self.cfg = cfg
        self.path = vm.folder(cfg["name"])
        self.dimensions = (cfg["width"], cfg["height"])
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.channel = None
        self.rotation = None
        self.frame_lock = threading.Lock()
        self.latest = None
        self.offset = 0
        self.touch = None
        self.pressed = False
        self.frames = 0
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def publish(self, dest, out):
        w, h, angle, data = self.latest
        rotation = self.rotation if self.rotation is not None else angle
        delta = (rotation - angle) % 4
        if delta:
            # streamScreenshot follows the emulated sensor, which differs
            # from the logical display when an app locks its orientation.
            turns = (
                None,
                Bitmap.Transpose.ROTATE_90,
                Bitmap.Transpose.ROTATE_180,
                Bitmap.Transpose.ROTATE_270,
            )
            img = Bitmap.frombuffer("RGBA", (w, h), data, "raw", "RGBA", 0, 1).transpose(turns[delta])
            w, h = img.size
            data = img.tobytes()
        fcntl.flock(out, fcntl.LOCK_EX)
        try:
            self.frames += 1
            struct.pack_into("<4I", dest, 0, w, h, 1, self.frames)
            dest[16:] = data
            self.dimensions = (w, h)
            self.offset = rotation
            self.ready.set()
        finally:
            fcntl.flock(out, fcntl.LOCK_UN)

    def orientation(self):
        # Read only the primary display orientation. Republish even when the
        # screen is static and there won't be another frame after rotation.
        while not self.closed.is_set():
            try:
                line = run(
                    sdk.ADB,
                    "-s",
                    google.serial(self.cfg),
                    "shell",
                    "dumpsys display | grep mCurrentOrientation",
                    timeout=3,
                    env=sdk.environment(),
                    strict=False,
                )
                match = re.search(r"mCurrentOrientation=([0-3])", line)
                if match and int(match[1]) != self.rotation:
                    with self.frame_lock:
                        self.rotation = int(match[1])
                        if self.latest and self.offset != self.rotation:
                            self.publish(self.dest, self.out)
            except (OSError, RuntimeError):
                pass
            self.closed.wait(0.55)

    @contextmanager
    def watch(self, dest, out):
        self.dest, self.out = dest, out
        threading.Thread(target=self.orientation, daemon=True).start()
        try:
            yield
        finally:
            self.closed.set()
            with self.frame_lock:
                self.latest = None
                self.dest = self.out = None

    def run(self):
        n = self.cfg["width"] * self.cfg["height"] * 4
        target = self.path / "frame.rgba"
        target.unlink(missing_ok=True)
        try:
            with (
                tempfile.NamedTemporaryFile(prefix="PacketEmu-", suffix=".rgba") as raw,
                target.open("x+b") as out,
            ):
                target.chmod(0o600)
                staging = Path(raw.name).resolve()
                raw.truncate(n)
                out.truncate(16 + n)
                with (
                    mmap.mmap(raw.fileno(), n) as pixels,
                    mmap.mmap(out.fileno(), 16 + n) as dest,
                    self.watch(dest, out),
                ):
                    while not self.closed.is_set():
                        try:
                            address, headers = endpoint(self.cfg)
                            request = Format(format=1)
                            request.transport.channel = 1
                            request.transport.handle = "file://" + str(staging)
                            with grpc.insecure_channel(
                                address,
                                options=[
                                    ("grpc.enable_http_proxy", 0),
                                    ("grpc.max_receive_message_length", n + 65536),
                                ],
                            ) as channel:
                                self.channel = channel
                                self.touch = channel.unary_unary(
                                    "/android.emulation.control.EmulatorController/sendTouch",
                                    request_serializer=Contact.SerializeToString,
                                )
                                self.headers = headers
                                stream = channel.unary_stream(
                                    "/android.emulation.control.EmulatorController/streamScreenshot",
                                    request_serializer=Format.SerializeToString,
                                    response_deserializer=Image.FromString,
                                )
                                for frame in stream(request, metadata=headers):
                                    if self.closed.is_set():
                                        return
                                    w, h = frame.format.width, frame.format.height
                                    if w * h * 4 != n or (frame.image and len(frame.image) != n):
                                        continue
                                    with self.frame_lock:
                                        self.latest = (
                                            w,
                                            h,
                                            frame.format.rotation.rotation,
                                            frame.image or pixels,
                                        )
                                        self.publish(dest, out)
                                        if self.closed.is_set():
                                            return
                        except (OSError, ValueError, RuntimeError, grpc.RpcError) as exc:
                            if not self.closed.is_set():
                                note(self.cfg["name"] + " · 画面通道正在重连 " + type(exc).__name__)
                        with self.frame_lock:
                            self.latest = None
                        self.channel = self.touch = None
                        if not google.live(self.cfg):
                            return
                        self.closed.wait(0.6)
        finally:
            self.closed.set()
            target.unlink(missing_ok=True)

    def contact(self, p):
        phase = p["phase"]
        if phase not in ("down", "move", "up") or not self.touch:
            return
        if phase != "down" and not self.pressed:
            return
        x, y = [max(0, min(1, float(v))) for v in p["point"]]
        # The emulator accepts coordinates relative to the unrotated panel.
        for _ in range(self.offset % 4):
            x, y = 1 - y, x
        event = Contact()
        event.touches.add(
            x=round(x * (self.cfg["width"] - 1)),
            y=round(y * (self.cfg["height"] - 1)),
            identifier=1,
            pressure=0 if phase == "up" else 512,
        )
        self.touch(event, metadata=self.headers, timeout=1)
        self.pressed = phase != "up"

    def close(self):
        if self.pressed:
            try:
                self.contact(dict(phase="up", point=(0, 0)))
            except (grpc.RpcError, ValueError):
                pass
        self.closed.set()
        if channel := self.channel:
            channel.close()
        self.thread.join(timeout=3)
