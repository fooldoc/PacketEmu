import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch

from packetemu.recorder import Recorder


class PolicyTests(unittest.TestCase):
    def hello(self, host="site.test", port=443):
        return Obj(
            context=Obj(server=Obj(address=(host, port)), client=Obj(id="peer")),
            client_hello=Obj(sni=host),
            ignore_connection=False,
            conn=Obj(sni=host, id="failed", error="tls alert certificate unknown"),
        )

    @patch("packetemu.recorder.send")
    def test_encrypted_fallback_is_scoped(self, send):
        rec = Recorder(True)
        rec.tls_failed_client(self.hello())
        self.assertEqual(send.call_args.args[0]["phase"], "error")
        for other in (self.hello(port=8443), self.hello(host="different.test")):
            rec.tls_clienthello(other)
            self.assertFalse(other.ignore_connection)
        req = self.hello()
        Recorder(True).tls_clienthello(req)
        self.assertFalse(req.ignore_connection)
        rec.tls_clienthello(req)
        self.assertTrue(req.ignore_connection)
        entry = send.call_args.args[0]
        self.assertEqual(entry["phase"], "tunnel")
        self.assertFalse(entry.get("status"))
        self.assertNotIn("request", entry)
        with patch("packetemu.recorder.time.monotonic", return_value=1e16):
            later = self.hello()
            rec.tls_clienthello(later)
            self.assertFalse(later.ignore_connection)

    @patch("packetemu.recorder.send")
    def test_normal_disconnect_and_mac_proxy(self, send):
        for is_guest in (False, True):
            rec = Recorder(is_guest)
            hello = self.hello()
            if is_guest:
                hello.conn.error = "connection closed"
            rec.tls_failed_client(hello)
            rec.tls_clienthello(hello)
            self.assertFalse(hello.ignore_connection)


class LiveResponseTests(unittest.TestCase):
    def flow(self, encoding="identity"):
        from mitmproxy import http
        import time

        req = http.Request.make("GET", "https://example.test/stream")
        req.timestamp_start = time.time()
        res = http.Response.make(
            200,
            b"",
            {"content-type": "text/event-stream; charset=utf-8", "content-encoding": encoding},
        )
        return Obj(id="flow-id", request=req, response=res, error=None, websocket=None)

    @patch("packetemu.recorder.send")
    def test_live_sse_updates_even_before_close(self, send):
        rec = Recorder(True)
        f = self.flow()
        rec.responseheaders(f)
        data = "data: 测试\n\n".encode()
        self.assertEqual(f.response.stream(data), data)
        interim = send.call_args.args[0]
        self.assertEqual(interim["phase"], "streaming")
        self.assertEqual(interim["response"]["body"], data.decode())
        self.assertEqual(f.response.stream(b"data: [DONE]\n\n"), b"data: [DONE]\n\n")
        self.assertEqual(f.response.stream(b""), b"")
        rec.response(f)
        result = send.call_args.args[0]
        self.assertIn("[DONE]", result["response"]["body"])
        self.assertEqual(result["stream"], "SSE")
        self.assertEqual(result["id"], interim["id"])
        self.assertFalse(rec.streams)

    @patch("packetemu.recorder.send")
    def test_compression_preview_is_bounded_on_disconnect(self, send):
        import gzip
        from packetemu.recorder import LIMIT

        rec = Recorder(True)
        f = self.flow("gzip")
        rec.responseheaders(f)
        data = gzip.compress(b"a" * (3 * LIMIT))
        self.assertEqual(f.response.stream(data), data)
        f.error = "server closed connection"
        rec.error(f)
        final = send.call_args.args[0]
        self.assertEqual(len(final["response"]["body"]), LIMIT)
        self.assertTrue(final["response"]["truncated"])
        self.assertIn("未自动重发", final["note"])
        self.assertFalse(rec.streams)
