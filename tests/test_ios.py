import unittest
import tempfile
import subprocess
import json
from pathlib import Path
import http.client
from urllib.parse import urlsplit
from unittest.mock import patch

from packetemu import ios, pac


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.runtime = "com.apple.CoreSimulator.SimRuntime.iOS-26-5"
        self.model = "com.apple.CoreSimulator.SimDeviceType.iPhone-17"
        self.data = {
            "runtimes": [
                dict(identifier=self.runtime, name="iOS 26.5", isAvailable=True, supportedDeviceTypes=[
                    dict(identifier=self.model, productFamily="iPhone", name="iPhone 17"),
                ]),
                dict(identifier="com.apple.CoreSimulator.SimRuntime.tvOS-26-5", isAvailable=True),
            ],
            "devices": {self.runtime: [
                dict(udid="A", state="Shutdown", isAvailable=True, name="Demo", deviceTypeIdentifier=self.model),
                dict(udid="B", state="Booted", isAvailable=True, name="Demo", deviceTypeIdentifier=self.model),
                dict(udid="C", isAvailable=False),
            ]},
        }
        with patch.object(ios, "find_developer", return_value=None):
            self.sim = ios.Simulator()

    def test_ios_only_and_unavailable_xcode(self):
        self.assertEqual(self.sim.list()["devices"], [])
        info = ios.catalog(self.data)
        self.assertEqual(len(info["runtimes"]), 1)
        self.assertEqual([d["id"] for d in info["devices"]], ["A", "B"])
        self.assertEqual(info["devices"][0]["model"], "iPhone 17")

    def test_validate_model_and_exact_udid(self):
        with patch.object(self.sim, "list", return_value=ios.catalog(self.data)), patch.object(self.sim, "ctl") as ctl:
            with self.assertRaises(ValueError):
                self.sim.create("Demo", self.runtime, "Unsupported")
            with self.assertRaises(ValueError):
                self.sim.dispatch("iosDelete", dict(id="B", name="Demo"))
            with self.assertRaises(ValueError):
                self.sim.dispatch("iosDelete", dict(id="A", name="Wrong"))
            with self.assertRaises(ValueError):
                self.sim.dispatch("iosShutdown", dict(id="booted"))
            ctl.assert_not_called()
            self.sim.dispatch("iosShutdown", dict(id="B"))
            ctl.assert_called_once_with("shutdown", "B")
            self.sim.dispatch("iosDelete", dict(id="A", name="Demo"))
            ctl.assert_called_with("delete", "A")

    def test_simulator_tools_are_lazy(self):
        with patch.object(ios, "find_developer", return_value=None) as discover:
            sim = ios.Simulator()
            discover.assert_not_called()
            self.assertEqual(sim.dispatch("iosList", {})["devices"], [])
            discover.assert_called_once()


class RoutingTests(unittest.TestCase):
    def test_only_exact_hostnames_allowed(self):
        self.assertEqual(pac.domains("API.test, api.test  cdn.test"), ["api.test", "cdn.test"])
        for text in ("", "*.test", "example.test:123", "http://example.test", "example.test/abc"):
            with self.assertRaises(ValueError):
                pac.domains(text)

    def test_global_pac_forwards_http_and_https_without_a_host_list(self):
        urls = ["https://one.example.test/", "http://two.test:8080/foo", "https://127.0.0.1/",
                "http://localhost/", "https://[::1]/", "ftp://two.test/file"]
        script = pac.script_for([], 51111, global_capture=True).decode()
        program = script + "console.log(JSON.stringify(" + json.dumps(urls) + \
            ".map(u => FindProxyForURL(u, new URL(u).hostname))))"
        actual = json.loads(subprocess.check_output(["node", "-e", program]))
        self.assertEqual(actual, ["PROXY 127.0.0.1:51111; DIRECT"] * 2 + ["DIRECT"] * 4)
        self.assertIn(b"probe.packetemu.test", pac.script_for([], 51111))

    def test_global_capture_stop_and_unauthorized_start(self):
        from packetemu.service import Service, SYSTEM_SOURCE
        with tempfile.TemporaryDirectory() as tmp, patch.object(pac, "BACKUP", Path(tmp)/"backup.json"), \
                patch.object(pac, "services") as services, patch.object(pac, "launch") as launch, \
                patch.object(pac, "finish") as finish, patch("packetemu.service.Proxy"), \
                patch.object(Service, "watch_route"):
            service = dict(id="network", name="Wi-Fi", previous={}, primary=True)
            services.return_value = [service]
            svc = Service()
            with self.assertRaises(ValueError):
                svc.dispatch("globalCapture", dict(enabled=True))
            launch.assert_not_called()
            launch.side_effect = lambda info: service.update(previous={
                "ProxyAutoConfigURLString": info["url"], "ProxyAutoConfigEnable": 1}) or "session"
            finish.side_effect = lambda session: service.update(previous={})
            active = svc.dispatch("globalCapture", dict(enabled=True, confirmed=True))
            self.assertTrue(active["global"])
            self.assertEqual(active["hosts"], [])
            self.assertIn(SYSTEM_SOURCE, svc.routes)
            svc.dispatch("stopProxy", {})
            finish.assert_called_once_with("session")
            self.assertFalse(svc.routes)
            self.assertIsNone(svc.routing.status())
            self.assertFalse(pac.BACKUP.exists())

    def test_restore_only_our_own_pac_and_recover_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pac, "BACKUP", Path(tmp)/"backup.json"), \
                patch.object(pac, "services") as services, patch.object(pac, "network") as network, \
                patch.object(pac, "launch") as launch:
            previous = {"ProxyAutoConfigEnable": 0, "ProxyAutoConfigURLString": "http://example.test/old"}
            service = dict(id="network", name="Wi-Fi", previous=previous)
            services.return_value = [service]
            launch.side_effect = lambda info: service.update(previous={
                "ProxyAutoConfigURLString": info["url"], "ProxyAutoConfigEnable": 1})
            network.side_effect = lambda op, **info: service.update(previous=info["previous"])
            routing = pac.Routing()
            routing.start("sim", "network", "api.example.test", 51234)
            url = urlsplit(routing.info["url"])
            with self.assertRaises(ValueError):
                routing.start("other", "network", "example.test", 51235)
            conn = http.client.HTTPConnection(url.hostname, url.port, timeout=2)
            try:
                conn.request("GET", url.path)
                script = conn.getresponse().read()
                self.assertIn(b"api.example.test", script)
                self.assertIn(b"PROXY 127.0.0.1:51234; DIRECT", script)
            finally:
                conn.close()
            service["previous"] = {"ProxyAutoConfigURLString": url.geturl()}
            restored = pac.Routing()
            restored.stop()
            network.assert_called_with("restore", **routing.info)
            network.reset_mock()
            service["previous"] = {"ProxyAutoConfigURLString": "http://example.test/new"}
            routing.stop()
            network.assert_not_called()
            self.assertFalse(pac.BACKUP.exists())
