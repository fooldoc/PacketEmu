"""Persistent per-device stdin channel for keystrokes, text and legacy touch."""

import os
import select
import subprocess
import time
from pathlib import Path
from . import sdk
from .common import note

HELPER = Path(__file__).with_name("PacketInput.jar")
REMOTE = "/data/local/tmp/packetemu-input.jar"


class Touch:
    def __init__(self):
        self.proc = None
        self.serial = None
        self.retry = 0

    def expect(self, token, timeout):
        stop = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        buf = b""
        while time.monotonic() < stop:
            if not select.select([fd], [], [], max(0, stop - time.monotonic()))[0]:
                break
            data = os.read(fd, 4096)
            if not data:
                raise OSError("设备输入进程已退出")
            lines = (buf + data).split(b"\n")
            buf = lines.pop()[-256:]
            for line in lines:
                if line.strip() == token:
                    return
                if line.strip() in (b"PE_ERROR", b"PE_REJECT"):
                    raise RuntimeError("设备拒绝输入")
        raise TimeoutError("设备输入响应超时")

    def close(self):
        proc, self.proc = self.proc, None
        self.serial = None
        if proc is None:
            return
        proc.stdin.close()
        try:
            proc.wait(timeout=0.6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()

    def ready(self, device, keyboard=False):
        if device.api and device.api >= 30 and not keyboard:
            return False
        if self.proc and self.proc.poll() is None and self.serial == device.serial:
            return True
        self.close()
        if not HELPER.is_file() or time.monotonic() < self.retry:
            return False
        try:
            device.command("push", HELPER, REMOTE, timeout=10)
            # Android M only supports a PTY. Nougat supports the raw shell protocol.
            shell = ["shell", "stty -echo;"] if device.api == 23 else ["shell", "-T"]
            classpath = REMOTE if device.api >= 30 else "/system/framework/input.jar:" + REMOTE
            self.proc = subprocess.Popen(
                [
                    sdk.ADB,
                    "-s",
                    device.serial,
                    *shell,
                    "CLASSPATH=" + classpath + " app_process /system/bin PacketInput",
                ],
                env=sdk.environment(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
            )
            self.expect(b"PE_READY", 12)
            self.serial = device.serial
            return True
        except (OSError, RuntimeError) as exc:
            self.close()
            self.retry = time.monotonic() + 60
            note(f"{device.name} 输入通道暂不可用 · {exc}")
            return False

    def send(self, device, *parts):
        keyboard = parts[0] in ("text", "button")
        if not self.ready(device, keyboard):
            if keyboard:
                raise RuntimeError("设备键盘通道未就绪，请重新启动设备")
            return device.shell("input", *parts)
        try:
            self.proc.stdin.write((" ".join(parts) + "\n").encode("ascii"))
            self.expect(b"PE_OK", 8)
            return ""
        except (OSError, RuntimeError) as exc:
            self.close()
            # A late acknowledgement must never cause a second tap.
            raise RuntimeError(f"{device.name} · {exc}，下次操作会重新连接") from exc
