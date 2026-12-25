# PacketEmu

**A free Android emulator and network inspector for Apple silicon Macs.**

[简体中文](README.md) · [Quick start](#quick-start) · [Network inspection](#network-inspection) · [Build from source](#build-from-source)

Run two versions of an app on separate Android devices, repeat the same action, and compare their requests and responses in separate tabs. PacketEmu manages system images, device windows, and traffic inspection in one macOS app. You can also inspect traffic from a Mac application without starting a virtual device.

## Choose an engine

| Engine | System images | Best for |
| --- | --- | --- |
| Standalone QEMU | Android 6 and 7.0, ARMv7 | Older 32-bit apps. Software emulation makes startup and installation slower |
| Standalone QEMU | Android 13, ARM64 | A Google AOSP kernel with a ReDroid debug system, without Google Play services |
| Android Emulator | Supported ARM64 images from Android 11 (API 30) onward | Hardware-accelerated devices with AOSP, Google APIs, or Google Play images |

Both engines can run at the same time. PacketEmu bundles standalone QEMU. When you select the Google engine, PacketEmu downloads official components into its private SDK and launches `qemu-system-aarch64-headless` directly. PacketEmu handles windows, touch input, keyboard events, and rotation. You can run it without installing Android Studio, a separate Android Emulator app, or proxy plug-ins.

Each device keeps the engine you chose at creation. Create another device to use a different engine. Hardware profiles set the screen aspect ratio and density. They do not reproduce every physical device feature. Check the image library for compatibility, as some entries are available for download only.

## Quick start

You need **macOS 15 or later, Apple silicon, and an internet connection**. Allow at least 12 GB of free disk space for the first installation and more for multiple devices. If you don't have an app bundle yet, [build it from source](#build-from-source).

The interface is in Simplified Chinese. The labels below match the app.

1. Launch PacketEmu and review the component licenses. After acceptance, the app downloads missing components such as ADB and system files. Retry interrupted setup in **偏好设置** (Preferences).
2. Open **镜像仓库** (Image Library), choose an engine, and search for `Android 13` or `API 33`. Each engine tab keeps its own search and filters. Look under **已下载** for local images.
3. Go to **虚拟设备 → 新建设备** (Devices → New Device). Select an engine, image, and device profile. Enable **启动时自动抓包** to start capturing on boot.
4. Start the device and select **安装 APK** under **应用调试**. Click a text field to use your Mac keyboard. Chinese input, ⌘V to paste, and Esc for Android Back are supported.
5. Open **网络抓包** (Network Capture). Filter by device, host, path, method, or status. Switch to **树形** to group calls by host and path. Open multiple requests in tabs to compare them.

**Device data persists across restarts.** Closing a device window hides it. Select **停止** to sync the disk and shut down. Force-quitting can lose pending writes. **再开一台** creates a fresh device with the same image and profile and a separate disk. To remove a device permanently, stop it, open **… → 删除设备**, and type its full name. Other devices and shared images remain intact.

## Network inspection

| Mode | How to use it |
| --- | --- |
| HTTP 代理 | Attach a running device or set your Mac test client's HTTP and HTTPS proxy to `127.0.0.1:8899`. An optional SOCKS5 port is available in Preferences |
| 模拟器 PCAP | Record raw packets from a selected Android device |
| 电脑网卡 | Authorize macOS to run the system tcpdump utility on one or all network interfaces |
| 导入 PCAP | Inspect an existing PCAP or PCAPNG file without booting Android |

- **HTTPS** — On a dedicated test device, select **… → 安装 HTTPS 用户证书**, follow the prompts, and restart the target app. The client must use the proxy and trust the user CA. Clients that reject it may produce only TLS errors or encrypted tunnel records. Raw packet capture preserves TLS encryption.
- **Inspect** — Explore formatted JSON or a collapsible tree, headers, URL parameters, WebSocket messages, live SSE and NDJSON previews, and raw gRPC payloads.
- **Resize** — Drag the divider between the list and the inspector. Double-click to reset it. List and tree views share the same width.
- **Find in details** — With a request selected, press ⌘F to search its URL and the current view. Use Enter and ⇧Enter to jump between matches, or Esc to clear. JSON tree search reveals the path to a match. Each tab remembers its query. Use ⌘⇧F to search the request list.
- **Edit fields** — In **编辑重发**, edit query parameters, headers, and `application/x-www-form-urlencoded` fields in rows. Switch to **原文** to check the original text. Edited fields are encoded again, and untouched parameters keep their original spelling. Use **URL 编码** per header to encode its value. JSON bodies retain the text editor and formatter.
- **Copy and replay** — **复制 cURL** copies a fully retained request without sending it. **编辑重发** edits and replays text requests to the same origin. Replay removes common authentication headers. Check the URL, body, and custom headers for secrets.

Only inspect apps and traffic you own or have permission to test. Avoid sensitive accounts on debug images. Remove credentials from cURL commands, logs, and captures before sharing. PacketEmu leaves the Mac system proxy and Keychain unchanged.

Devices, the private SDK, certificates, logs, and capture files live under `~/Library/Application Support/PacketEmu/`. The proxy history holds up to 2,500 records or about 64 MiB in memory, with a 256 KiB preview per request or response. Quitting clears this history. Saved PCAP files remain on disk.

## Build from source

Install the Xcode Command Line Tools, Python 3.12, Zig 0.13.0, and JDK 17 or 21. The frontend tests also need Node.js, and the native keyboard test needs a logged-in macOS desktop session. If needed, set `ZIG` to the compiler executable and `JAVA_HOME` to your JDK directory.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
bash scripts/test.sh
bash scripts/build.sh
open dist/PacketEmu.app
```

The first build downloads and verifies prebuilt dependencies and the Android D8 compiler. Homebrew is optional. The resulting `dist/PacketEmu.app` is ad hoc signed for local use and has not been notarized by Apple. The tests run without a physical device, APK, or existing Android SDK.

| Directory | Contents |
| --- | --- |
| [native/](native/) | Swift, AppKit, and WebKit desktop windows, plus Android boot and input helpers |
| [frontend/](frontend/) | Local UI, offline image catalog, request and JSON inspectors |
| [packetemu/](packetemu/) | Python service, engine management, image installation, capture, and request export |
| [scripts/](scripts/) | Build scripts, checks, dependency manifest, and third-party notices |
| [tests/](tests/) | Python, Node.js, and Swift regression tests |

Run `python -m scripts.catalog` to refresh the bundled offline catalog. The installer gets download URLs, checksums, and license terms from Google's repository.

## Third-party components

PacketEmu downloads [Android SDK](https://developer.android.com/studio/terms) components after license acceptance. The standalone QEMU configuration for Android 13 also downloads a [ReDroid](https://github.com/remote-android/redroid-doc) filesystem. The desktop app uses [QEMU](https://www.qemu.org/), [mitmproxy](https://mitmproxy.org/), and [Lucide icons](frontend/LUCIDE-LICENSE.txt). See the [build manifest](scripts/bottles.json) and [Python dependencies](requirements.txt) for versions and sources. Built bundles include notices in `Contents/Resources/Notices`. Review the licenses and corresponding source requirements before redistribution.
