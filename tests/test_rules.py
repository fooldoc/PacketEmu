import concurrent.futures
import http.client
import http.server
import os
import queue
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from packetemu import rules, capture


class Echo(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", "0")))
        self.server.calls.append((self.path, body, self.headers))
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"received " + body)

    def log_message(self, *args):
        pass


class RulesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, PACKETEMU_HOME=temp.name))
        self.enterContext(patch.object(rules, "PATH", Path(temp.name) / "rules.json"))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        self.server.calls = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.events = queue.Queue()
        self.enterContext(patch.object(capture, "event", lambda k, v: self.events.put(v) if k == "breakpoint" else None))
        self.proxy = capture.Proxy(capture.History())
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.addCleanup(self.proxy.stop)
        self.proxy.start(self.port)
        self.source = dict(scheme="http", host="127.0.0.1", path="/test/*")
        self.config = rules.validate({})

    def configure(self, kind, **fields):
        item = {"from": self.source, "method": "POST", **fields}
        self.config[kind] = dict(enabled=True, items=[item])
        rules.save(self.config)

    def post(self, data=b"test", port=None):
        url = f"http://127.0.0.1:{port or self.server.server_port}/test/demo?n=2"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            conn.request("POST", url, data, {"Cookie": "test", "X-Example": "demo"})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_local_remote_repeat_and_live_switches(self):
        self.configure("remote", to=dict(port=self.server.server_port, path="/target/*"))
        self.assertEqual(self.post(port=1), (200, b"received test"))
        path, body, headers = self.server.calls[-1]
        self.assertEqual(path, "/target/demo?n=2")
        self.assertNotIn("Cookie", headers)
        self.assertEqual(headers["Host"], f"127.0.0.1:{self.server.server_port}")
        self.configure("local", mime="application/json", body='{"ok":true}', status=201)
        self.assertEqual(self.post(), (201, b'{"ok":true}'))
        self.assertEqual(len(self.server.calls), 1)
        self.configure("local", mime="image/png", encoding="base64", body="AP8=", status=200)
        self.assertEqual(self.post(), (200, b"\x00\xff"))
        with self.assertRaises(ValueError):
            self.configure("local", mime="image/png", encoding="base64", body="invalid!", status=200)
        rules.save({})
        self.assertEqual(self.post(b"\x00\xff"), (200, b"received \x00\xff"))
        for _ in range(100):
            with self.proxy.history.lock:
                rows = [row for row, _ in self.proxy.history.rows.values()
                        if row.get("request", {}).get("encoding") == "base64" and row["status"]]
            if rows:
                break
            time.sleep(.02)
        self.assertEqual(self.proxy.repeat(rows[0]["id"]), 200)
        self.assertEqual(len(self.server.calls), 3)
        self.assertEqual(self.server.calls[-1][1], b"\x00\xff")
        self.assertNotIn("Cookie", self.server.calls[-1][2])
        self.assertEqual(self.server.calls[-1][2]["X-Example"], "demo")

    def test_break_edit_continue_and_disable(self):
        self.configure("break", phase="both")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            response = pool.submit(self.post)
            item = self.events.get(timeout=5)
            self.assertEqual(item["phase"], "request")
            self.assertFalse(self.server.calls)
            self.assertTrue(self.proxy.resume(dict(token=item["token"], edit={
                "path": "/changed", "headers": [["X-Example", "edited"]], "body": "changed",
            })))
            item = self.events.get(timeout=5)
            self.assertEqual(item["phase"], "response")
            self.assertEqual(item["body"], "received changed")
            self.assertEqual(self.server.calls[-1][0], "/changed")
            self.assertEqual(self.server.calls[-1][2]["X-Example"], "edited")
            self.assertTrue(self.proxy.resume(dict(token=item["token"], edit={"status": 202, "body": "new"})))
            self.assertEqual(response.result(), (202, b"new"))
            response = pool.submit(self.post)
            self.events.get(timeout=5)
            rules.save({})
            self.assertEqual(response.result(timeout=4), (200, b"received test"))

    def test_drop_stops_request_before_origin(self):
        self.configure("break", phase="request")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            response = pool.submit(self.post)
            item = self.events.get(timeout=4)
            self.assertTrue(self.proxy.resume(dict(token=item["token"], drop=True)))
            with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError)):
                response.result(timeout=5)
            self.assertFalse(self.server.calls)

    def test_match_and_preserve_host(self):
        self.source.update(path="/TEST/*", query="N=2")
        self.configure("remote", to=dict(port=self.server.server_port, path="/x/", query="z=3"),
                       preserve=True, sensitive=False)
        self.assertEqual(self.post(port=1), (200, b"received test"))
        self.assertEqual(self.server.calls[0][0], "/x/demo?z=3")
        self.assertEqual(self.server.calls[0][2]["Host"], "127.0.0.1:1")

    def test_bad_rules(self):
        with self.assertRaises(ValueError):
            self.configure("remote", to=dict(host="bad/host"))
        with self.assertRaises(ValueError):
            self.configure("local", status=100, mime="text/plain", body="")
        with self.assertRaises(ValueError):
            rules.validate_edit({"headers": [["Content-Length", "10"]]})
        with self.assertRaises(ValueError):
            rules.validate_edit({"headers": [["X-Example", "a\r\nb"]]})
