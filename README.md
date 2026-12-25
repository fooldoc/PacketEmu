# PacketEmu

**免费 Android 模拟器与网络抓包工具，适用于 Apple 芯片 Mac。**

[English](README.en.md) · [快速上手](#快速上手) · [网络调试](#网络调试) · [从源码构建](#从源码构建)

PacketEmu is a free Android emulator and network inspector for Apple silicon Macs.

在两台虚拟设备上安装同一个应用的不同版本，做一次相同的操作，再按设备对比请求与响应。PacketEmu 把镜像下载、设备管理和抓包放在同一个 macOS 应用里，也能单独用来调试 Mac 上的网络流量。

## 选择运行内核

| 内核 | 可选系统 | 适用场景 |
| --- | --- | --- |
| 独立 QEMU | Android 6、7.0（ARMv7） | 测试旧版 32 位应用。使用软件模拟，启动和安装较慢 |
| 独立 QEMU | Android 13（ARM64） | 使用 Google AOSP 内核和 ReDroid 调试系统，无 Google Play 服务 |
| Android Emulator | Android 11 起（API 30+）的受支持 ARM64 镜像 | 优先体验硬件加速。可按需选择 AOSP、Google APIs 或 Google Play 镜像 |

两种内核可以同时运行。PacketEmu 内置独立 QEMU，选择 Google 内核时会按需下载官方组件，直接启动私有 SDK 中的 `qemu-system-aarch64-headless`。设备窗口、触控、键盘和横竖屏切换由 PacketEmu 管理。运行时无需安装 Android Studio、独立的 Android Emulator 应用或代理插件。

每台设备在创建时绑定一个内核。想切换内核时，请用另一种内核新建设备。机型预设决定画面比例与密度，不能保证具备相应真机的全部硬件能力。部分镜像仅供下载，具体支持情况以镜像仓库的标记为准。

## 快速上手

需要 **macOS 15 或更高版本、Apple 芯片和网络连接**。建议首次安装预留至少 12 GB 磁盘空间，多开时需要更多空间。没有应用包时，请先[从源码构建](#从源码构建)。

1. 打开 PacketEmu，阅读并确认所需组件的许可。应用会检查本地组件，下载缺少的 ADB 和系统文件。中断后可在「偏好设置」重试。
2. 打开「镜像仓库」，选择内核标签，搜索 `Android 13` 或 `API 33`。两个标签分别保留搜索和筛选条件。下载完成后可在「已下载」中查找镜像。
3. 进入「虚拟设备」→「新建设备」，选择内核、系统镜像和模拟机型。需要调试流量时，勾选「启动时自动抓包」。
4. 启动设备，在「应用调试」中选择「安装 APK」。点击设备里的输入框即可使用 Mac 键盘，支持中文输入、⌘V 粘贴和 Esc 返回。
5. 打开「网络抓包」，按设备、域名、路径、方法或状态码筛选。切换到「树形」可以按主机和路径折叠相同接口，在多个标签中对比不同请求。

**设备数据会保留。** 关闭设备窗口只会隐藏画面。点击「停止」可同步数据并关机，重启后继续使用原数据盘。强制结束进程可能丢失尚未写入的数据。「再开一台」复用镜像和机型，新设备拥有独立的数据盘。永久删除前，请先停止设备，在「…」→「删除设备」中输入完整设备名。删除不会影响其他设备和共享镜像。

## 网络调试

| 入口 | 用法 |
| --- | --- |
| HTTP 代理 | 接入运行中的设备，或把 Mac 测试客户端的 HTTP 和 HTTPS 代理设为 `127.0.0.1:8899`。可在偏好设置中另启 SOCKS5 |
| 模拟器 PCAP | 采集指定虚拟设备的原始网络包 |
| 电脑网卡 | 经 macOS 授权后调用系统 tcpdump，采集指定网卡或全部网卡的流量 |
| 导入 PCAP | 打开已有的 PCAP 或 PCAPNG 文件，无需启动模拟器 |

- **HTTPS** 在专用测试设备的「…」菜单中选择「安装 HTTPS 用户证书」，按提示完成安装后重启目标应用。客户端须使用代理并信任该证书。拒绝证书的连接可能只显示 TLS 错误或加密直通记录。原始抓包不会解密 HTTPS。
- **查看与对比** 支持 JSON 格式化和折叠树、请求头、URL 参数、WebSocket 消息、SSE 与 NDJSON 流式预览，以及 gRPC 原始内容。
- **调整分栏** 拖动列表与详情之间的竖线，双击恢复均分。列表和树形视图共用当前宽度。
- **搜索详情** 选中记录后按 ⌘F，在右侧搜索当前视图和 URL。按 Enter 或 ⇧Enter 在匹配项间跳转，Esc 清空。JSON 结构会自动展开命中项的路径。每个请求标签独立记忆关键词，⌘⇧F 仍可搜索左侧列表。
- **编辑参数** 在「编辑重发」里逐行增删 URL 参数、请求头和 `application/x-www-form-urlencoded` 表单字段。可切换原文核对编码。未修改的参数保留原始写法，修改后会重新编码。请求头按行勾选「URL 编码」。JSON 正文仍可在文本框中编辑并格式化。
- **复制与重发** 「复制 cURL」导出已完整保留的请求，不会自动发送。「编辑重发」支持修改文本请求并发往原站。重发会移除常见认证头，URL、正文或自定义头里仍可能有敏感数据。

仅调试自己拥有或已获授权的应用与流量。请勿在调试镜像中使用敏感账号，分享 cURL、日志或抓包文件前请移除凭据。PacketEmu 不修改 Mac 的系统代理或钥匙串。

设备、私有 SDK、证书、日志和抓包文件位于 `~/Library/Application Support/PacketEmu/`。代理会话列表只保留在内存中，最多 2,500 条或约 64 MiB，每侧正文预览上限 256 KiB。退出应用会清空会话列表，已保存的 PCAP 文件仍保留。

## 从源码构建

构建工具包括 Xcode 命令行工具、Python 3.12、Zig 0.13.0 和 JDK 17 或 21。前端测试另需 Node.js，原生键盘测试需在登录的 macOS 图形会话中运行。如果 Zig 或 JDK 不在 PATH 中，可设置 `ZIG` 指向编译器、`JAVA_HOME` 指向 JDK 目录。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
bash scripts/test.sh
bash scripts/build.sh
open dist/PacketEmu.app
```

首次构建会下载并校验预编译依赖和 Android D8 工具，无需本机安装 Homebrew。生成的 `dist/PacketEmu.app` 使用本地临时签名，未经 Apple 公证。运行测试无需真实设备、APK 或已安装的 Android SDK。

| 目录 | 内容 |
| --- | --- |
| [native/](native/) | Swift、AppKit 和 WebKit 桌面窗口，Android 端的启动和输入辅助程序 |
| [frontend/](frontend/) | 本地界面、离线镜像目录、请求与 JSON 查看器 |
| [packetemu/](packetemu/) | Python 本地服务、双内核管理、镜像安装、抓包和请求导出 |
| [scripts/](scripts/) | 构建、校验、依赖清单与第三方声明 |
| [tests/](tests/) | Python、Node.js 和 Swift 回归测试 |

运行 `python -m scripts.catalog` 可更新提交到仓库的离线镜像目录。实际下载地址、校验值和许可来自 Google 官方目录。

## 第三方组件

[Android SDK](https://developer.android.com/studio/terms) 组件在用户确认许可后下载。独立 QEMU 的 Android 13 还会下载 [ReDroid](https://github.com/remote-android/redroid-doc) 文件系统。桌面应用使用 [QEMU](https://www.qemu.org/)、[mitmproxy](https://mitmproxy.org/) 和 [Lucide 图标](frontend/LUCIDE-LICENSE.txt)。依赖版本与来源见 [构建清单](scripts/bottles.json) 和 [Python 依赖](requirements.txt)，构建后的第三方声明位于 `Contents/Resources/Notices`。分发前请核对各组件许可及相应源码提供要求。
