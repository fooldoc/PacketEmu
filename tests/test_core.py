import hashlib
import http.client
import http.server
import json
import os
import socket
import struct
import subprocess
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest.mock import patch

store = tempfile.TemporaryDirectory()
os.environ["PACKETEMU_HOME"] = store.name
os.environ.pop("PACKETEMU_SDK", None)
from packetemu import sdk, vm, android, capture, packets, recorder, common


class EngineTests(unittest.TestCase):
    def test_search_content_returns_only_retained_hits_and_locations(self):
        history = capture.History()
        row = dict(
            id="a", method="POST", url="https://test.invalid/v1?q=%E6%B5%8B%E8%AF%95",
            request=dict(body="one", headers=[["X-Demo", "value"]], wire="not-searchable"),
            response=dict(body="z" * 9000 + "<tag>[A].*", headers=[["Date", "today"]]),
        )
        history.add(row)
        history.add(dict(row, id="b", response={}))
        for query, side, part in [
            ("测试", "request", "params"), ("ONE", "request", "raw"),
            ("x-demo", "request", "headers"), ("today", "response", "headers"),
            ("<tag>[a].*", "response", "raw"),
        ]:
            results = history.search(query, ["a", "removed"])
            self.assertEqual(list(results), ["a"])
            hit = results["a"]
            self.assertEqual((hit["side"], hit["part"]), (side, part))
            self.assertEqual(hit["match"].lower(), query.lower())
            self.assertLessEqual(len(hit["before"]), 12)
        self.assertFalse(history.search("not-searchable", ["a"]))
        self.assertFalse(history.search("today", ["b"]))
        history.add(dict(row, response={}))
        self.assertFalse(history.search("today", ["a"]))

    def test_worker_owns_protocol_stdin(self):
        # ADB forwards stdin by default. A child trying to drain it must see EOF.
        program = """
from packetemu.common import run
import sys
print(run(sys.executable, '-c', 'import sys; print(len(sys.stdin.read()))'))
print(sys.stdin.read(), end="")
"""
        with tempfile.TemporaryDirectory() as folder:
            messages = '{"action":"catalog"}\n{"action":"input"}\n' * 20
            result = subprocess.run(
                [sys.executable, "-c", program],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "PACKETEMU_HOME": folder},
                input=messages,
                text=True,
                capture_output=True,
                timeout=10,
                check=True,
            )
        self.assertEqual(result.stdout, "0\n" + messages)
        self.assertEqual(common.run("/bin/cat", input="explicit"), "explicit")

    def test_offline_catalog_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sdk, "CACHE", Path(folder)):
            cached = Path(folder) / "aosp.xml"
            cached.write_text("<repository/>")
            with (
                patch.object(sdk, "urlopen", side_effect=TimeoutError("offline")) as fetch,
                patch.object(sdk, "note"),
            ):
                self.assertFalse(sdk.source("aosp", False)[1])
                fetch.assert_not_called()
                self.assertTrue(sdk.source("aosp", True)[1])
                fetch.assert_called_once()
                self.assertEqual(cached.read_text(), "<repository/>")

    def test_catalog_download_only(self):
        key = "system-images;android-33;google_apis;arm64-v8a"
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(sdk, "ROOT", Path(folder)),
            patch.dict(sdk.catalog, clear=True),
            patch.object(common, "send"),
        ):
            path = Path(folder) / "image.part"
            path.write_bytes(b"fixture")
            sdk.catalog[key] = dict(
                key=key,
                image=True,
                api=33,
                version="13",
                title="Android",
                flavor="google_apis",
                source="google_apis",
                abi="arm64-v8a",
                size=7,
                rev="1",
                license=None,
                compatible=False,
                url="unused",
            )
            with (
                patch.object(sdk, "ARCH", "aarch64"),
                patch.object(sdk, "fetch", return_value=path),
                patch.object(sdk, "unpack") as unpack,
            ):
                sdk.install([key])
                unpack.assert_not_called()
            row = sdk.image_rows()[0]
            self.assertEqual(Path(row["archive"]).read_bytes(), b"fixture")
            self.assertFalse(row["installed"])
            self.assertFalse(row["compatible"])
            self.assertNotIn("url", row)
            with self.assertRaises(ValueError):
                sdk.archive_path("system-images;android-33;../../test;arm64")

    def test_touch_gestures(self):
        d = android.Device("Test")
        with (
            patch.object(d, "connect"),
            patch.object(android, "info", return_value=dict(width=600, height=1068)),
            patch.object(d.touch, "send") as send,
        ):
            d.control(dict(a=[0.835, 0.31], b=[0.835, 0.31], ms=60))
            send.assert_called_with(d, "tap", "500", "331")
            d.control(dict(a=[0, 0], b=[1, 1], ms=200))
            send.assert_called_with(d, "swipe", "0", "0", "599", "1067", "200")
            d.control(dict(a=[0, 0], b=[0, 0], ms=850))
            send.assert_called_with(d, "swipe", "0", "0", "0", "0", "850")

    def test_keyboard_commits_utf8_over_device_pipe(self):
        import base64

        d = android.Device("Keys")
        d.api = 33
        value = "游戏 1234 @/。😀\n'$%s'"
        with (
            patch.object(d, "connect"),
            patch.object(d.touch, "send") as send,
            patch.object(d, "shell") as shell,
        ):
            d.control(dict(key="text", text=value))
            send.assert_called_once_with(d, "text", base64.b64encode(value.encode()).decode())
            shell.assert_not_called()
            for key, code, meta in (
                ("enter", 66, 0),
                ("delete", 67, 0),
                ("left", 21, 0),
                ("selectAll", 29, 4096),
            ):
                d.control(dict(key=key))
                send.assert_called_with(d, "button", str(code), str(meta))
            send.reset_mock()
            for invalid in ("x" * 16385, "u\0v", None):
                with self.assertRaises(ValueError):
                    d.control(dict(key="text", text=invalid))
            d.control(dict(key="text", text=""))
            send.assert_not_called()

    def test_keyboard_never_falls_back_to_shell(self):
        d = android.Device("Offline")
        with patch.object(d.touch, "ready", return_value=False), patch.object(d, "shell") as shell:
            with self.assertRaises(RuntimeError):
                d.touch.send(d, "text", "YQ==")
            shell.assert_not_called()

    def test_landscape_frame_and_gesture_share_coordinates(self):
        from packetemu import arm64
        import io

        d = android.Device("Rotating")
        cfg = dict(width=540, height=960, api=33)
        data = bytes([12, 34, 56, 255]) * (540 * 960)
        with tempfile.TemporaryDirectory() as tmp, patch.object(vm, "folder", return_value=Path(tmp)):
            folder = Path(tmp)
            common.save_json(folder / "vm.json", cfg)
            with patch.object(threading.Thread, "start"):
                d.display = arm64.Display(folder, cfg, "Test")
            with d.display.target.open("w+b") as f:
                frame = bytearray(len(data) + 16)
                for w, h in ((540, 960), (960, 540), (540, 960)):
                    stream = io.BytesIO(struct.pack("<4I", w, h, 1, 1) + data)
                    d.display.copy_frames(stream, frame, f.fileno())
                    f.seek(0)
                    f.write(frame)
                    f.flush()
                    self.assertEqual(d.display.dimensions, (w, h))
                    # Check the same shared memory format read by FrameReader.swift.
                    f.seek(0)
                    self.assertEqual(struct.unpack("<4I", f.read(16)), (w, h, 1, 1))
                    self.assertEqual(f.read(), data)
                    with patch.object(d, "connect"), patch.object(d.touch, "send") as send:
                        d.control(dict(a=[0, 0], b=[1, 1], ms=200, landscape=w < h))
                        send.assert_not_called()
                        d.control(dict(a=[0, 0], b=[1, 1], ms=200, landscape=w > h))
                        send.assert_called_once_with(
                            d, "swipe", "0", "0", str(w - 1), str(h - 1), "200"
                        )
                        if w > h:
                            p = [639 / 959, 304 / 539]
                            d.control(dict(a=p, b=p, ms=80, landscape=True))
                            send.assert_called_with(d, "tap", "639", "304")

    def test_apk_transfer_finishes_before_install(self):
        device = android.Device("Test24")
        package = dict(abi=["armeabi-v7a"], minimum=21, package="test.fixture", version="1.0")
        with (
            patch.object(android, "apk_info", return_value=package),
            patch.object(device, "connect"),
            patch.object(device, "shell", side_effect=["armeabi-v7a", "24"]),
            patch.object(device, "command", return_value="Success") as cmd,
            patch.object(android, "update"),
            patch.object(common, "send"),
        ):
            path = str(common.ROOT / "demo.apk")
            self.assertEqual(device.install(path), package)
            cmd.assert_called_once_with("install", "--no-streaming", "-r", path, timeout=1500)

    def test_device_boundary(self):
        self.assertTrue(len(sdk.profiles()) > 10)
        for name in ("../a", "", "a;b", "a" * 29):
            with self.assertRaises(ValueError):
                android.create(name, sorted(sdk.SUPPORTED)[0], "pixel")
        self.assertEqual(sdk.package_dir("emulator"), sdk.SDK / "emulator")
        for key in ("emulator/../other", "system-images;android-../foo;default;arm", "../platform-tools"):
            with self.assertRaises(ValueError):
                sdk.package_dir(key)
        with self.assertRaises(ValueError):
            sdk.install(["emulator/../other"])

    def test_bad_archive(self):
        dest = common.ROOT / "demo.zip"
        with zipfile.ZipFile(dest, "w") as f:
            f.writestr("../test", "abc")
        with self.assertRaises(ValueError):
            sdk.unpack({"key": "platform-tools"}, dest)

    def test_bad_checksum(self):
        key = hashlib.sha256(b"aaa").hexdigest()
        file = sdk.CACHE / (key + ".part")
        file.write_bytes(b"bbb")
        with patch.object(common, "send"), self.assertRaises(RuntimeError):
            sdk.fetch(dict(sha=key, size=3, title="test"))
        self.assertFalse(file.exists())

    def test_decode(self):
        self.assertEqual(recorder.payload(b"hello")["body"], "hello")
        self.assertEqual(recorder.payload(b"\x00")["encoding"], "base64")
        self.assertTrue(recorder.payload(b"a" * (recorder.LIMIT + 1))["truncated"])
        self.assertIn(b"10.0.2.15", vm.ethernet_v2())
        self.assertEqual(packets.packet("1.33 IP a.1 > b.53: UDP, length 32")["protocol"], "DNS")
        self.assertEqual(packets.packet("2.33 IP a.443 > b.1: UDP, length 55")["protocol"], "UDP/443")

    @unittest.skipUnless(sys.platform == "darwin", "macOS decoder")
    def test_stream(self):
        frame = bytes.fromhex(
            "ffffffffffff52540012345608004500001c00000000401100000a00020f0a000203ea60003500080000"
        )
        dest = common.PCAP / "stream.pcap"
        dest.write_bytes(
            struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
            + struct.pack("<IIII", 1, 5555, len(frame), len(frame))
            + frame
        )
        rows = []
        sink = type("Sink", (), {"add": rows.append})
        with patch.object(packets, "event"):
            for source in ("file", "android"):
                stream = packets.Packets(sink)
                stream.start(source, path=dest)
                time.sleep(0.35)
                stream.stop()
        self.assertEqual([r["protocol"] for r in rows], ["DNS", "DNS"])


class LocalHTTP(unittest.TestCase):
    def test_edit_replay(self):
        calls = []
        forms = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length")))
                if self.headers.get_content_type() == "application/x-www-form-urlencoded":
                    forms.append((self.path, raw, self.headers.get_all("X-Tag"), self.headers.get("X-Box")))
                else:
                    calls.append(
                        (self.path, json.loads(raw), self.headers.get("Cookie"), self.headers.get("Authorization"))
                    )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        hist = capture.History()
        proxy = capture.Proxy(hist)
        headers = {"Content-Type": "application/json", "Cookie": "fixture", "Authorization": "test"}
        url = "http://127.0.0.1:%d/demo" % server.server_port
        with patch.object(capture, "event"), patch.object(common, "send"):
            try:
                proxy.start(port)
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                client.request("POST", url + "?q=1", b'{"id":1}', headers)
                self.assertEqual(client.getresponse().read(), b'{"ok":true}')
                client.close()
                for _ in range(50):
                    with hist.lock:
                        saved = [r for r, s in hist.rows.values() if r["status"] == 200]
                    if saved:
                        break
                    time.sleep(0.03)
                first = saved[0]
                self.assertEqual(json.loads(first["response"]["body"]), {"ok": True})
                self.assertEqual(
                    proxy.replay(
                        first["id"], "POST", url + "?q=2", list(headers.items()), '{"id":2}'
                    ),
                    200,
                )
                with self.assertRaises(ValueError):
                    proxy.replay(first["id"], "GET", "http://elsewhere.invalid", [], "")
                self.assertEqual(
                    calls,
                    [
                        ("/demo?q=1", {"id": 1}, "fixture", "test"),
                        ("/demo?q=2", {"id": 2}, None, None),
                    ],
                )
                form = "word=%E6%B5%8B%E8%AF%95+%2B%26%3D&key=A&key=B&flag"
                form_headers = [
                    ("Content-Type", "application/x-www-form-urlencoded"),
                    ("X-Tag", "one"),
                    ("X-Tag", "two"),
                    ("X-Box", "b%3Dtest%2B"),
                    ("Content-Length", "2"),
                ]
                self.assertEqual(
                    proxy.replay(first["id"], "POST", url + "?x=a%2Bb", form_headers, form), 200
                )
                self.assertEqual(
                    forms, [("/demo?x=a%2Bb", form.encode(), ["one", "two"], "b%3Dtest%2B")]
                )
                for bad in [("X-Demo", "test\r\nX-Injected: 1"), ("Bad Header", "test")]:
                    with self.assertRaises(ValueError):
                        proxy.replay(first["id"], "POST", url, [bad], form)
                hist.clear()
            finally:
                proxy.stop()
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
