"""Local end-to-end HTTPS fixture. No host certificate or proxy settings are changed."""

import asyncio
import datetime
import http.client
import http.server
import ipaddress
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from mitmproxy import addons, master, options

from packetemu import recorder
from packetemu.export import curl_command


class Fixture(http.server.BaseHTTPRequestHandler):
    count = 0

    def do_GET(self):
        type(self).count += 1
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: start\n\n")
        self.wfile.flush()
        time.sleep(1.3)
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *a):
        pass


def local_cert(path):
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=2))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    (path / "test.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (path / "test.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


async def exercise(path):
    Fixture.count = 0
    local_cert(path)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(path / "test.crt", path / "test.key")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proxy = master.Master(
        options.Options(
            confdir=str(path),
            mode=[f"regular@127.0.0.1:{port}"],
            ssl_verify_upstream_trusted_ca=str(path / "test.crt"),
        )
    )
    proxy.addons.add(*addons.default_addons(), recorder.Recorder(True))
    proxy.options.update(connection_strategy="lazy", stream_large_bodies="5m", http2=True)
    events = []
    ready = asyncio.Event()

    def collect(row):
        if row.get("ready"):
            ready.set()
        else:
            events.append(row)

    def get(ca):
        with_context = ssl.create_default_context(cafile=path / ca)
        client = http.client.HTTPSConnection("127.0.0.1", port, context=with_context, timeout=5)
        client.set_tunnel("127.0.0.1", srv.server_port)
        try:
            now = time.monotonic()
            client.request("GET", "/test")
            response = client.getresponse()
            assert response.status == 200
            assert response.readline() == b"data: start\n"
            first = time.monotonic() - now
            assert b"[DONE]" in response.read()

            assert first < 1.25
        finally:
            client.close()

    with patch.object(recorder, "send", side_effect=collect):
        runner = asyncio.create_task(proxy.run())
        try:
            await asyncio.wait_for(ready.wait(), 6)
            await asyncio.to_thread(get, "mitmproxy-ca-cert.pem")
            assert any(
                x.get("phase") == "streaming"
                and x["protocol"] == "HTTPS"
                and x["stream"] == "SSE"
                and "start" in x["response"]["body"]
                for x in events
            )
            assert any(
                x.get("phase") == "response" and "[DONE]" in x["response"]["body"] for x in events
            )
            try:
                await asyncio.to_thread(get, "test.crt")
            except ssl.SSLCertVerificationError:
                pass
            else:
                raise AssertionError("unexpected trust")
            await asyncio.sleep(0.4)
            await asyncio.to_thread(get, "test.crt")
            assert any(r["phase"] == "error" and r["protocol"] == "TLS" for r in events)
            assert events[-1]["phase"] == "tunnel" and "response" not in events[-1]
            assert Fixture.count == 2
            # Export the decrypted HTTP request, never the event stream or
            # the TLS-only record. Trust the local fixture for this run only.
            finished = next(row for row in events if row.get("phase") == "response")
            command = curl_command(finished)
            assert f"https://127.0.0.1:{srv.server_port}/test" in command
            assert "[DONE]" not in command
            replay = await asyncio.to_thread(
                subprocess.run, ["/bin/sh"], cwd=path,
                input=(command+" --noproxy '*' --cacert test.crt").encode(),
                check=True, timeout=8, capture_output=True,
                env={"PATH":"/usr/bin:/bin"},
            )
            assert b"[DONE]" in replay.stdout
            assert Fixture.count == 3

        finally:
            proxy.shutdown()
            await runner
            srv.shutdown()
            srv.server_close()


class LocalTlsTests(unittest.TestCase):
    def test_sse_then_end_to_end_tls_after_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            asyncio.run(exercise(Path(d)))
