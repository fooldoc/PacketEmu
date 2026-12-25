"""Regression tests for engine separation, an initialized data disk and deletion."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from packetemu import android, google, sdk, vm
from packetemu.common import read_json, save_json

KEY = "system-images;android-35;default;arm64-v8a"


class DualEngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.devices = self.root / "devices"
        self.devices.mkdir()
        (self.root / "logs").mkdir()
        for module in (android, vm, google):
            self.enterContext(patch.object(module, "AVD", self.devices))
        self.enterContext(patch.object(google, "ROOT", self.root))
        self.enterContext(patch.object(sdk, "SDK", self.root / "sdk"))
        self.enterContext(patch.object(sdk, "status", return_value={"emulator": True}))
        self.enterContext(
            patch.object(
                google.shutil, "disk_usage", return_value=type("Disk", (), {"free": 12 * 1024**3})
            )
        )
        self.source = sdk.package_dir(KEY)
        self.source.mkdir(parents=True)
        for n in ("kernel-ranchu", "ramdisk.img", "system.img", "vendor.img"):
            (self.source / n).write_bytes(b"demo")

    def create(self, name="Demo"):
        return android.create(name, KEY, "pixel", True, "google")

    def test_catalog_isolated_and_recent_images_without_userdata_template(self):
        self.assertEqual(sdk.local_images("google"), [KEY])
        self.assertNotIn(KEY, sdk.local_images())
        for k in (
            KEY.replace("35", "36.1"),
            KEY.replace("35;default", "35-ext15;google_apis"),
            sdk.API33,
        ):
            self.assertTrue(sdk.google_supported(k))
        for k in (
            KEY.replace("35", "23"),
            KEY.replace("35", "35-beta"),
            KEY.replace("arm64-v8a", "x86_64"),
        ):
            self.assertFalse(sdk.google_supported(k))
        self.assertRaises(ValueError, android.create, "Bad", KEY, "pixel", False, "system")
        self.assertRaises(ValueError, android.create, "Bad", KEY, "pixel", False, "qemu")

    def test_headless_only_and_no_snapshot_reset(self):
        d = self.create()
        path = vm.folder(d["name"])
        cfg = read_json(path / "vm.json", {})
        with (
            patch.object(google, "port_pair", return_value=5556),
            patch.object(google.subprocess, "Popen") as process,
            patch.object(google.socket, "create_connection"),
        ):
            process.return_value.pid = 121212
            process.return_value.poll.return_value = None
            google.start(cfg)
            command = process.call_args.args[0]
            self.assertEqual(command[0].name, "qemu-system-aarch64-headless")
            self.assertIn("-no-window", command)
            self.assertIn("-no-snapshot", command)
            self.assertIn("-grpc-use-token", command)
            self.assertNotIn("-wipe-data", command)
            self.assertNotIn("-read-only", command)
        self.assertEqual(sdk.environment()["ANDROID_SDK_ROOT"], str(sdk.SDK))

    def test_initialized_disks_are_never_silently_replaced(self):
        d = self.create()
        path = vm.folder("Demo")
        for k in ("userdata-qemu.img", "userdata-qemu.img.qcow2"):
            (path / k).write_bytes(b"persist")
        google.mark_initialized(d)
        (path / "userdata-qemu.img.qcow2").unlink()
        with patch.object(google.subprocess, "Popen") as spawn:
            self.assertRaises(RuntimeError, google.start, read_json(path / "vm.json", {}))
            spawn.assert_not_called()
        self.assertEqual((path / "userdata-qemu.img").read_bytes(), b"persist")

    def test_delete_rejects_active_stale_and_unmanaged_devices(self):
        d = self.create()
        other = self.create("Other")
        self.assertNotEqual(d["serial"], other["serial"])
        identity = d["deviceId"]
        self.assertRaises(ValueError, android.delete_device, "../Demo", identity)
        self.assertRaises(ValueError, android.delete_device, "Demo", other["deviceId"])
        with patch.object(google, "live", return_value=True):
            self.assertRaises(ValueError, android.delete_device, "Demo", identity)
        self.assertTrue(android.delete_device("Demo", identity))
        self.assertFalse(vm.folder("Demo").exists())
        self.assertFalse(google.descriptor(d).exists())
        self.assertTrue(vm.folder("Other").is_dir())
        self.assertTrue(google.descriptor(other).exists())
        self.assertTrue((self.source / "system.img").is_file())
        self.create()
        self.assertRaises(ValueError, android.delete_device, "Demo", identity)

    def test_legacy_qemu_volume_survives_enumeration(self):
        path = vm.folder("Previous")
        path.mkdir()
        cfg = dict(api=23, serial="PE_legacy", name="Previous", port=0)
        save_json(path / "vm.json", cfg)
        (path / "data.img").write_bytes(b"keep")
        self.assertEqual(android.info("Previous")["engine"], "qemu")
        self.assertEqual((path / "data.img").read_bytes(), b"keep")
        self.assertEqual(read_json(path / "vm.json", {}), cfg)
        bad = vm.folder("Ref")
        bad.symlink_to(path, target_is_directory=True)
        self.assertRaises(ValueError, android.delete_device, "Ref", "PE_legacy")
        self.assertTrue(path.exists())

    def test_detach_restores_proxy_once_and_only_stops_the_selected_route(self):
        from packetemu.service import Service

        service = Service.__new__(Service)
        guest, route, other = Mock(), Mock(), Mock()
        guest.name = "Demo"
        service.routes = {"Demo": route, "Other": other}
        with patch.object(service, "device", return_value=guest):
            service.dispatch("detach", {"name": "Demo"})
            guest.detach.assert_called_once_with()
            route.stop.assert_called_once_with()
            other.stop.assert_not_called()
            self.assertEqual(service.routes, {"Other": other})

    def test_app_locked_rotation_rotates_the_image_and_touch_together(self):
        import struct
        import threading
        from packetemu.stream import Display

        surface = Display.__new__(Display)
        surface.rotation = 1
        surface.frames = 0
        surface.ready = threading.Event()
        surface.cfg = {"width": 2, "height": 3}
        surface.headers = ()
        surface.touch = Mock()
        surface.latest = (2, 3, 0, b"".join(bytes([i, 0, 0, 255]) for i in range(6)))
        dest = bytearray(16 + 24)
        with tempfile.TemporaryFile() as lock:
            surface.publish(dest, lock)
        self.assertEqual(struct.unpack("<4I", dest[:16]), (3, 2, 1, 1))
        self.assertEqual(list(dest[16::4]), [1, 3, 5, 0, 2, 4])
        surface.contact({"phase": "down", "point": [0, 0]})
        pt = surface.touch.call_args.args[0].touches[0]
        self.assertEqual((pt.x, pt.y), (1, 0))
        surface.contact({"phase": "up", "point": [1, 1]})
        pt = surface.touch.call_args.args[0].touches[0]
        self.assertEqual((pt.x, pt.y, pt.pressure), (0, 2, 0))
