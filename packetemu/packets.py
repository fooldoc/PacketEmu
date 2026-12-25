"""Read live macOS BPF or emulator PCAP via the OS decoder. No persistent privileged helper."""

import ctypes as c
import functools
import struct
import os
import re
import subprocess
import threading
import time
import uuid
import select
import socket
from pathlib import Path
from .common import PCAP, event, note

TCPDUMP = "/usr/sbin/tcpdump"
FILTERS = {
    "all": [],
    "tcp": ["tcp"],
    "udp": ["udp"],
    "dns": ["port", "53"],
    "icmp": ["icmp", "or", "icmp6"],
    "quic": ["udp", "and", "port", "443"],
    "http": ["tcp", "and", "(", "port", "80", "or", "port", "443", ")"],
}


def interfaces():
    return ["pktap,all"] + [i for _, i in socket.if_nameindex() if re.fullmatch("[a-zA-Z0-9_.-]+", i)]


def authorized_stream(interface, filter_key):
    if interface not in interfaces() or filter_key not in FILTERS:
        raise ValueError("请选择本机网卡和已知协议")
    # This call is made only in response to the separate macOS capture confirmation.
    # No shell, user-authored arguments, file paths or credentials enter the privileged command.
    argv = ["-p", "-i", interface, "-U", "-s", "0", "-w", "-", *FILTERS[filter_key]]
    if interface == "pktap,all":
        argv[0:0] = ["-y", "RAW"]
    sec = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    libc = c.CDLL(None)
    libptr = c.c_void_p
    libc.fileno.argtypes = [libptr]
    libc.fclose.argtypes = [libptr]
    auth, stream = libptr(), libptr()
    if sec.AuthorizationCreate(None, None, 0, c.byref(auth)):
        raise PermissionError("无法创建 macOS 授权请求")
    try:
        args = (c.c_char_p * (len(argv) + 1))(*(a.encode() for a in argv), None)
        status = sec.AuthorizationExecuteWithPrivileges(
            auth, TCPDUMP.encode(), 0, args, c.byref(stream)
        )
        if status or not stream.value:
            raise PermissionError(f"网卡抓包未获授权 ({status})，可使用本地代理或导入 PCAP")
        fd = os.dup(libc.fileno(stream))
        libc.fclose(stream)
        return os.fdopen(fd, "rb", 0)
    finally:
        sec.AuthorizationFree(auth, 8)


def packet(line):
    m = re.match(r"^([0-9]+\.[0-9]+)\s+(.*)$", line)
    if not m:
        return None
    text = m[2]
    endpoints = re.search(r"(?:IP6?\s+)?(\S+) > (\S+?): ", text)
    src, dst = (endpoints[1], endpoints[2]) if endpoints else ("", text[:80])
    proto = next(
        (
            p
            for p in ("ICMP6", "ICMP", "ARP", "UDP", "TCP", "SCTP", "IGMP")
            if re.search(r"\b" + p + r"\b", text, re.I)
        ),
        "IP",
    )
    if ".53" in (src[-3:], dst[-3:]):
        proto = "DNS"
    elif proto == "UDP" and (src.endswith(".443") or dst.endswith(".443")):
        proto = "UDP/443"
    size = re.search(r"(?:length |tcp )(\d+)", text, re.I)
    return dict(
        id=uuid.uuid4().hex,
        ts=float(m[1]),
        method="PKT",
        protocol=proto,
        host=dst,
        path=src,
        url=text,
        status=0,
        size=int(size[1]) if size else 0,
        request={"body": text},
        response={},
    )


@functools.lru_cache
def pipe_prefix():
    # Some Apple tcpdump builds probe and consume the first word on non-seekable
    # stdin. Detect this with an empty capture. Never change the on-disk packet file.
    header = struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    for prefix in (b"", header[:4]):
        test = subprocess.run(
            [TCPDUMP, "-nn", "-r", "-"],
            input=prefix + header,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=4,
        )
        if test.returncode == 0:
            return prefix
    raise RuntimeError("系统 PCAP 解码器无法读取数据流")


class Packets:
    def __init__(self, history):
        self.history = history
        self.lock = threading.Lock()
        self.on_limit = None
        self.stop_event = threading.Event()
        self.thread = None
        self.path = None
        self.source = ""

    def state(self):
        return dict(
            active=bool(self.thread and self.thread.is_alive() and not self.stop_event.is_set()),
            file=str(self.path or ""),
            source=self.source,
        )

    def start(self, source, interface="en0", filter="all", path=None):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError("已有网卡或文件会话，请先停止")
            pipe_prefix()
            stream = None
            if source == "mac":
                stream = authorized_stream(interface, filter)
                path = PCAP / (time.strftime("Mac-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6] + ".pcap")
            elif source not in ("file", "android"):
                raise ValueError("无效的来源")
            self.path = Path(path)
            self.source = source
            self.stop_event.clear()
            self.thread = threading.Thread(target=self.read, args=(stream,), daemon=True)
            self.thread.start()
            return self.state()

    def read(self, stream):
        proc = subprocess.Popen(
            [TCPDUMP, "-l", "-nn", "-tt", "-q", "-r", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

        def decode():
            for raw in proc.stdout:
                row = packet(raw.decode(errors="replace").strip())
                if row:
                    self.history.add(
                        {
                            **row,
                            "source": {"android": "Android PCAP", "mac": "Mac PCAP", "file": "PCAP"}[
                                self.source
                            ],
                        }
                    )

        t = threading.Thread(target=decode, daemon=True)
        t.start()
        first = True
        try:
            with self.path.open("xb" if stream else "rb") as f:
                while True:
                    if self.stop_event.is_set() and self.source != "android":
                        break
                    if stream:
                        if not select.select([stream], [], [], 0.25)[0]:
                            continue
                        chunk = stream.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        if f.tell() >= 512 * 1024**2:
                            note("网卡抓包达到 512 MB，已自动停止")
                            break
                    else:
                        chunk = f.read(65536)
                        if not chunk:
                            if self.source == "android" and not self.stop_event.is_set():
                                time.sleep(0.2)
                                continue
                            break
                    if first:
                        chunk = pipe_prefix() + chunk
                        first = False
                    data = memoryview(chunk)
                    while data:
                        data = data[proc.stdin.write(data) :]
                    if self.source == "android" and f.tell() >= 512 * 1024**2:
                        note("设备抓包达到 512 MB，已自动停止")
                        break
        except Exception as exc:
            note(str(exc))
        finally:
            if stream:
                stream.close()
            if self.source == "android" and not self.stop_event.is_set() and self.on_limit:
                self.on_limit()
            proc.stdin.close()
            proc.wait()
            t.join(2)
            if proc.returncode and not first:
                event("notice", proc.stderr.read().decode(errors="replace")[-300:])
            proc.stderr.close()
            proc.stdout.close()
            self.stop_event.set()
            event("raw", self.state())

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(2)
        return self.state()
