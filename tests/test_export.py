import gzip
import http.server
import os
import pty
import subprocess
import tempfile
import threading
import unittest

from mitmproxy.http import Request

from packetemu.export import curl_command, detail


class Echo(http.server.BaseHTTPRequestHandler):
    def do_PATCH(self):
        self.server.received = (
            self.path,
            self.headers,
            self.rfile.read(int(self.headers.get("Content-Length", 0))),
        )
        compressed = "gzip" in self.headers.get("Accept-Encoding", "")
        self.send_response(200 if compressed else 204)
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if compressed:
            self.wfile.write(gzip.compress(b'{"ok":true}'))

    def log_message(self, *args):
        pass


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        os.environ.setdefault("PACKETEMU_HOME", tmp.name)
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def row(self, body=b"", encoded=False):
        from packetemu.recorder import request_message

        url = f"http://127.0.0.1:{self.server.server_port}/api/../v1/data?o=a'b&tag=1&tag=2&x=[3]"
        req = Request.make("PATCH", url, body)
        req.headers.add("X-Tag", "O'Brien + $(printf SHOULD_NOT_RUN)")
        req.headers.add("X-Tag", "two")
        req.headers.add("Cookie", "demo=example")
        req.headers.add("X-Empty", "")
        req.headers.add("Proxy-Authorization", "local-only")
        if encoded:
            req.headers["Content-Encoding"] = "gzip"
        return {
            "protocol": "HTTP",
            "url": url,
            "method": "PATCH",
            "request": request_message(req),
        }

    def check_echo(self, row, body):
        # Use stdin so even a command containing a large synthetic body
        # doesn't need to fit the OS per-argument limit.
        result = subprocess.run(
            check=False,
            args=["/bin/zsh" if os.path.exists("/bin/zsh") else "/bin/sh", "-f"],
            input=curl_command(row).encode(),
            capture_output=True,
            timeout=10,
            env={"NO_PROXY": "*", "no_proxy": "*", "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        path, headers, received = self.server.received
        self.assertEqual(path, "/api/../v1/data?o=a'b&tag=1&tag=2&x=[3]")
        self.assertEqual(
            headers.get_all("x-tag"), ["O'Brien + $(printf SHOULD_NOT_RUN)", "two"]
        )
        self.assertEqual(headers["Cookie"], "demo=example")
        self.assertEqual(headers["X-Empty"], "")
        for name in ("Proxy-Authorization", "User-Agent", "Accept", "Content-Type"):
            self.assertNotIn(name, headers)
        self.assertEqual(body, received)

    def test_text_and_binary(self):
        for data in (
            b"",
            b"=not-a-command",
            "@'中文' $(printf SHOULD_NOT_RUN)".encode(),
            b"\x00\xff\r\nabc",
        ):
            self.check_echo(self.row(data), data)

    def test_compressed_response_in_terminal(self):
        row = self.row(b"word=demo")
        row["request"]["headers"].append(("accept-encoding", "gzip, br, zstd"))
        cmd = curl_command(row)
        self.assertNotIn("\n", cmd)
        self.assertNotIn("gzip, br, zstd", cmd)
        self.assertIn("--compressed", cmd)
        # A pipe would mask curl's refusal to write gzip bytes to a terminal.
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        result = subprocess.run(
            ["/bin/zsh" if os.path.exists("/bin/zsh") else "/bin/sh", "-f", "-c", cmd],
            stdout=slave, stderr=subprocess.PIPE, timeout=10,
            env={"NO_PROXY": "*", "no_proxy": "*", "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.read(master, 1024), b'{"ok":true}')
        self.assertEqual(self.server.received[2], b"word=demo")

    def test_compressed_and_oversize_unchanged(self):
        raw = b'{"id": 12345678901234567890}'
        compressed = gzip.compress(raw)
        row = self.row(compressed, encoded=True)
        self.assertEqual(detail(row)["request"]["body"], raw.decode())
        self.assertNotIn("wire", detail(row)["request"])
        self.check_echo(row, compressed)
        raw = bytes(range(256)) * 1200
        row = self.row(raw)
        self.assertTrue(detail(row)["request"]["truncated"])
        self.assertFalse(detail(row)["curlError"])
        self.check_echo(row, raw)

    def test_missing_body_and_non_http(self):
        row = self.row()
        row["request"]["truncated"] = True
        self.assertRaises(ValueError, curl_command, row)
        self.assertRaises(ValueError, curl_command, {"protocol": "TLS"})
        self.assertRaises(ValueError, curl_command, {"protocol": "WSS"})
        row = self.row()
        row["request"]["headers"].append(("X-Injection", "abc\r\nX-Bad: true"))
        self.assertRaises(ValueError, curl_command, row)
        self.assertRaises(
            ValueError, curl_command, {**self.row(), "url": "file:///test"}
        )

    def test_https_head(self):
        row = self.row()
        cmd = curl_command(
            {
                **row,
                "protocol": "HTTPS",
                "method": "HEAD",
                "url": "https://example.test/?q=x",
            }
        )
        self.assertIn("--head", cmd)
        self.assertIn("https://example.test/?q=x", cmd)
        self.assertNotIn("--insecure", cmd)
        self.assertNotIn("--data", cmd)
