# PacketEmu

**[Download PacketEmu 0.5.3 DMG](https://github.com/fooldoc/PacketEmu/releases/download/v0.5.3/PacketEmu-0.5.3.dmg)** · Apple silicon · macOS 15+ · [Release notes and SHA-256](https://github.com/fooldoc/PacketEmu/releases/tag/v0.5.3)

Open the DMG and drag PacketEmu to Applications. This build is ad hoc signed and has not been notarized by Apple. macOS may block the first launch.

**Android and iOS simulator management and network inspection for Apple silicon Macs.**

[简体中文](README.md) · [Quick start](#quick-start) · [Network inspection](#network-inspection) · [Build from source](#build-from-source)

Run two versions of an app on separate Android devices, repeat the same action, and compare their requests and responses in separate tabs. PacketEmu manages system images, device windows, and traffic inspection in one macOS app. You can also inspect traffic from a Mac application without starting a virtual device.

![Request tree and formatted JSON response using sample data](docs/screenshots/capture.png)

| Android devices | iOS Simulator |
| --- | --- |
| ![Android devices and app versions](docs/screenshots/android.png) | ![iPhone and iPad simulators](docs/screenshots/ios.png) |

## Choose an engine

| Engine | System images | Best for |
| --- | --- | --- |
| Standalone QEMU | Android 6 and 7.0, ARMv7 | Older 32-bit apps. Software emulation makes startup and installation slower |
| Standalone QEMU | Android 13, ARM64 | A Google AOSP kernel with a ReDroid debug system, without Google Play services |
| Android Emulator | Supported ARM64 images from Android 11 (API 30) onward | Hardware-accelerated devices with AOSP, Google APIs, or Google Play images |
| iOS Simulator | Installed Xcode iOS runtimes | iPhone and iPad apps built for Simulator |

Both Android engines can run at the same time. PacketEmu bundles standalone QEMU. When you select the Google engine, PacketEmu downloads official components into its private SDK and launches `qemu-system-aarch64-headless` directly. PacketEmu handles windows, touch input, keyboard events, and rotation. You can run it without installing Android Studio, a separate Android Emulator app, or proxy plug-ins.

Each device keeps the engine you chose at creation. Create another device to use a different engine. Hardware profiles set the screen aspect ratio and density. They do not reproduce every physical device feature. Check the image library for compatibility, as some entries are available for download only.

## Quick start

You need **macOS 15 or later and Apple silicon**. Downloads require internet access. Allow at least 12 GB of free disk space for the first installation and more for multiple devices.

The interface is in Simplified Chinese. The labels below match the app.

1. Choose standalone QEMU, Android Emulator, iOS Simulator or capture only. No downloads run on launch. Android libraries use an offline catalog until you refresh or install a selected image and its dependencies. PacketEmu checks Xcode only when you select iOS.
2. Open **镜像仓库** (Image Library), choose an engine, and search for `Android 13` or `API 33`. Each engine tab keeps its own search and filters. Look under **已下载** for local images.
3. Go to **虚拟设备 → 新建设备** (Devices → New Device). Select an engine, image, and device profile. Enable **启动时自动抓包** to start capturing on boot.
4. Start the device and select **安装 APK** under **应用调试**. Click a text field to use your Mac keyboard. Chinese input, ⌘V to paste, and Esc for Android Back are supported.
5. Open **网络抓包** (Network Capture). Filter by device, host, path, method, or status. Switch to **树形** to group calls by host and path. Open multiple requests in tabs to compare them.

**Device data persists across restarts.** Closing a device window hides it. Select **停止** to sync the disk and shut down. Force-quitting can lose pending writes. **再开一台** creates a fresh device with the same image and profile and a separate disk. Clones start powered off unless you select **创建后启动**. To remove a device permanently, stop it, open **… → 删除设备**, check the device name, and click **确定删除**. Other devices and shared images remain intact.

### iOS Simulator

Install Xcode and an iOS runtime, then choose **iOS Simulator** in the device or image library. Xcode owns the runtimes and devices. Apple Simulator displays the screen. Deleting a device removes its Xcode data. Install a Simulator .app, launch by bundle ID, or open a URL. Select **接入抓包** after boot. Configure both proxies in your test client using the dedicated port shown. To inspect HTTPS, install the debug CA only in the test simulator. Run the HTTP and HTTPS checks to send local requests from the simulator.

Turn on **全局抓包** under HTTP proxy or in the iOS capture dialog to capture HTTP and HTTPS from apps using the active Mac network service’s system proxy. No host list is needed. Loopback requests stay direct. The switch affects both Mac and Simulator apps, including active debugging rules. Only use it in an authorized test environment. Disable the switch or stop capture to restore the previous configuration.

For a narrower scope, select **按域名接入** and enter the exact authorized hostnames. Confirming enables a temporary PAC for that Mac network service. Mac apps and other simulators accessing the same hosts share the system capture source. Reopen the test client. The checks now use system settings. Restore the proxy with **还原系统代理**, stop capture or quit normally. If recovery fails, check that service’s automatic proxy settings.

![iOS Simulator capture setup with the dedicated port, global capture, and certificate and test controls](docs/screenshots/ios-capture.png)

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
- **Search all records** — Combine the host, path and method filter with a search across retained request and response bodies, headers and decoded URL parameters. Both the list and tree show matching records. Open one to see the highlighted text. Esc clears the content search.
- **Favorites** — Star a single captured request in its details or context menu. Stars disappear when the corresponding records are cleared, evicted or lost on exit. Old endpoint favorites no longer apply.
- **Repeat** — Right-click a retained HTTP record to send the request again via the active proxy. Common authentication headers are stripped. Confirm requests that may change server state.
- **Proxy rules** — Right-click an HTTP request to prefill a rule or manage each global switch in Preferences. The first enabled match in each group wins. Use an exact host, an optional path with a trailing wildcard and optional exact query. Review sensitive data before saving. Rules and response text are stored in plain text in `rules.json`.
- **Map Local** prefills the selected response, with an option to use the request body. JSON is indented and binary content uses Base64. It returns your status, content type and inline response body without contacting the origin. It takes precedence over **Map Remote**, which forwards to another URL. Cross-origin forwarding removes common authentication headers. Check the body, query and custom headers before forwarding.
- **Break** pauses a request, response or both. Edit, resume or abort it. Up to 24 stages per proxy can wait for up to 120 seconds. Streamed content passes through. Binary and large bodies are read-only.
- **Find in details** — With a request selected, press ⌘F to search its URL and the current view. Use Enter and ⇧Enter to jump between matches, or Esc to clear. JSON tree search reveals the path to a match. Each tab remembers its query. Use ⌘⇧F to search the request list.
- **Edit fields** — In **编辑重发**, edit query parameters, headers, and `application/x-www-form-urlencoded` fields in rows. Switch to **原文** to check the original text. Edited fields are encoded again, and untouched parameters keep their original spelling. Use **URL 编码** per header to encode its value. JSON bodies retain the text editor and formatter.
- **Copy and replay** — **复制 cURL** copies a single-line command without sending it. For requests that accept compression, curl negotiates a supported encoding and decodes the response. **编辑重发** edits and replays text requests to the same origin. Replay removes common authentication headers. Check the URL, body, and custom headers for secrets.

Only inspect apps and traffic you own or have permission to test. Avoid sensitive accounts on debug images. Remove credentials from cURL commands, logs, and captures before sharing. PacketEmu only configures a Mac proxy if you enable global or domain routing. It does not install certificates in the Mac Keychain. Use the sidebar arrow or ⌘\ to hide or restore navigation.

Devices, the private SDK, certificates, logs, and capture files live under `~/Library/Application Support/PacketEmu/`. The proxy history holds up to 2,500 records or about 64 MiB in memory, with a 256 KiB preview per request or response. Quitting clears this history. Saved PCAP files remain on disk.

![Map Local response editor with sample data](docs/screenshots/map-local.png)

## Build from source

Install the Xcode Command Line Tools and JDK 17 or 21 on an Apple silicon Mac. From the project root, run

```sh
./build.sh          # Build and launch (same as ./build.sh run)
./build.sh build    # Force a rebuild of dist/PacketEmu.app without launching
./build.sh dmg      # Create dist/PacketEmu-<version>.dmg without launching
```

The first build needs network access. The script uses installed copies of uv, Python 3.12 and Zig 0.13.0 when available and downloads missing tools into `build/`. Installing uv requires `python3 -m pip`. Python dependencies go into `build/venv/`. You can set `ZIG` to the compiler executable and `JAVA_HOME` to your JDK directory.

The `run` and `dmg` commands reuse the app when the source is unchanged and its signature verifies. Quit PacketEmu with ⌘Q before rebuilding. To install from the DMG, open it and drag PacketEmu to Applications.

### Manual build and tests

For a manual build, also install Python 3.12 and Zig 0.13.0. The frontend tests need Node.js, and the native keyboard test needs a logged-in macOS desktop session.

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
