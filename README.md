# PacketEmu

**[下载 PacketEmu 0.5.3 DMG](https://github.com/fooldoc/PacketEmu/releases/download/v0.5.3/PacketEmu-0.5.3.dmg)** · Apple 芯片 Mac · [系统要求](#系统要求) · macOS 26.3 已验证 · [版本说明与 SHA-256](https://github.com/fooldoc/PacketEmu/releases/tag/v0.5.3)

打开 DMG，将 PacketEmu 拖到「应用程序」。此版本使用本地临时签名，未经 Apple 公证，首次打开时 macOS 可能会阻止启动。

[English](README.en.md) · [快速上手](#快速上手) · [网络调试](#网络调试) · [从源码构建](#从源码构建)

PacketEmu 在同一个 macOS 窗口里管理 Android 和 iOS 模拟器、查看网络请求和调试接口。可以只用抓包功能，首次启动不会自动下载模拟器组件或系统镜像。

![网络抓包界面，左侧按主机和路径展开请求，右侧查看选中请求的 JSON 响应](docs/screenshots/capture.png)

| Android 虚拟设备与应用管理 | iOS Simulator 与 Xcode 设备 |
| --- | --- |
| ![在不同 Android 版本上调试同一个应用](docs/screenshots/android.png) | ![管理 iPhone 和 iPad 模拟器](docs/screenshots/ios.png) |

以上截图使用示例数据。点击图片可查看大图。

## 系统要求

- **Mac**　v0.5.3 的 DMG 仅包含 Apple 芯片（arm64）版本，不支持 Intel Mac。已在 **macOS Tahoe 26.3** 上运行并验证，建议使用 macOS 26 系列。
- **macOS 15 兼容性**　[应用配置](native/Info.plist) 声明最低版本为 15.0，但发布包的主程序和系统代理助手的编译目标均为 16.0。按 [Apple 公布的系统版本](https://support.apple.com/zh-cn/109033)，15 之后的正式大版本是 26。macOS 15 尚未验证，不能保证正常运行。
- **仅网络抓包**　直接选择「只使用网络抓包」。无需安装 Android SDK、系统镜像或 Xcode。抓取电脑网卡流量时需要 macOS 授权。
- **运行 Android**　无需 Android Studio。首次安装所选镜像、ADB 和相关组件时需要联网。使用 ARM64 镜像需要硬件虚拟化。安装现成 DMG 无需准备 JDK、Python 或 Zig。
- **运行 iOS**　需要完整 Xcode 和至少一个可用的 iOS Simulator 运行时。仅安装命令行工具不够。已核对的组合为 Xcode 26.6 和 iOS 26.5，其他组合见 [Apple 的 Xcode 兼容性表](https://developer.apple.com/xcode/system-requirements)。

**Android 存储与内存**　镜像下载、解压和设备数据盘各占空间。镜像就绪后，创建独立 QEMU 设备 要求至少剩余 5 GiB，Android Emulator 要求至少剩余 4 GiB。独立 QEMU 的 Android 13 安装界面建议预留 12 GB 以上。每台 ARMv7 设备配置 1.5 GiB 内存，每台 ARM64 设备配置 3 GiB，另需为 macOS 和其他应用留出内存。

## 选择运行内核

想用 Android 11 至 17，优先打开 **Android Emulator**。调试旧版 32 位应用可选 **独立 QEMU**。两者都提供 Android 13，但使用的系统和可选服务不同。

| 镜像仓库 | 可用于创建设备的系统 | 架构与用途 |
| --- | --- | --- |
| 独立 QEMU（3 个镜像） | Android 6.0（API 23）、7.0（API 24）、13（API 33） | 6.0 和 7.0 使用 ARMv7 软件模拟。13 使用 ARM64 硬件加速，搭配 AOSP 内核与 ReDroid 13 调试系统，无 Google Play 服务 |
| Android Emulator（54 个镜像） | Android 11、12、12L、13、14、15、16、17（API 30–37） | ARM64 硬件加速。可选 AOSP、Google APIs、Google Play，部分版本另有扩展 API 或 16 KB 内存页镜像 |
| iOS Simulator | 所选 Xcode 中已安装且可用的 iOS 运行时 | 按运行时选择兼容的 iPhone 或 iPad 机型，在 Apple Simulator 中运行模拟器版 `.app` |

### 为什么仓库有 208 项，独立 QEMU 只显示 3 项？

v0.5.3 的 [离线目录](frontend/catalog.js) 包含 **208 个 Android 镜像条目**，同一版本可能有不同架构和服务。两个 Android 入口使用同一份目录，各自筛选。

- **独立 QEMU** 默认选中「QEMU 可启动」，只有上表中的 3 个镜像。切换到「全部架构」可浏览全部 208 项，标有「仅下载」的条目只能保存 ZIP，不能用该内核建机。
- **Android Emulator** 可选 **54 个 ARM64 镜像**。例如，要运行带 Google Play 的 Android 13，请在这个入口搜索 `API 33`，选择 Google Play 镜像。
- **iOS Simulator** 使用本机 Xcode 的运行时，不计入 Android 目录。要添加其他 iOS 版本，请在 Xcode 中安装对应运行时。

以上数量按 v0.5.3 的[界面筛选](frontend/app.js)和[安装条件](packetemu/sdk.py)核对。刷新官方目录后数量可能变化，未逐一实测全部镜像的启动和应用兼容性。系统镜像安装后才能创建对应的设备，每台设备绑定一个内核。

## 快速上手

以下步骤以 Android 为例。使用 iPhone 或 iPad 请直接查看 [iOS Simulator](#ios-simulator)。

1. 首次打开可选「独立 QEMU」「Android Emulator」「iOS Simulator」或「只使用网络抓包」。不会自动下载组件或镜像。选择 iOS 后才检查 Xcode，iOS 运行时由 Xcode 管理。
2. 打开「镜像仓库」，选择内核标签，搜索 `Android 13` 或 `API 33`。浏览时使用离线目录，刷新或安装时会访问官方仓库。点击「下载安装」后按提示确认许可，只安装所选镜像及所需依赖。可在「偏好设置 → 选择组件」单独修复已有设备。
3. 进入「虚拟设备」→「新建设备」，选择内核、系统镜像和模拟机型。需要调试流量时，勾选「启动时自动抓包」。
4. 启动设备，在「应用调试」中选择「安装 APK」。点击设备里的输入框即可使用 Mac 键盘，支持中文输入、⌘V 粘贴和 Esc 返回。
5. 打开「网络抓包」，按设备、域名、路径、方法或状态码筛选。切换到「树形」可以按主机和路径折叠相同接口，在多个标签中对比不同请求。

**设备数据会保留。** 关闭设备窗口只会隐藏画面。点击「停止」可同步数据并关机，重启后继续使用原数据盘。强制结束进程可能丢失尚未写入的数据。「再开一台」复用镜像和机型，新设备拥有独立的数据盘，默认不启动。需要立即开机时勾选「创建后启动」。永久删除前，请先停止设备，在「…」→「删除设备」中核对名称后点击「确定删除」。删除不会影响其他设备和共享镜像。

### iOS Simulator

安装完整 Xcode 和 iOS Simulator 运行时后，在「虚拟设备」切换到「iOS Simulator」。若未自动识别，可点「选择 Xcode」。在「镜像仓库」的第三个标签可以查看已安装的运行时和机型。运行时下载由 Xcode 管理。

- 设备与 Xcode 共用，画面和触控由 Apple Simulator 提供。退出 PacketEmu 后 iOS 设备仍可运行。删除会同时删除 Xcode 中对应的设备与数据。
- 「安装 .app」需要为 iOS Simulator 编译的应用，不支持真机 IPA。可从「…」通过 Bundle ID 打开应用或打开网址。
- 启动模拟器后点「接入抓包」。对于支持自定义代理的测试应用，将 HTTP 和 HTTPS 代理设为面板上的专用地址。停止抓包后端口可能改变。
- **全局抓包** 在「网络抓包 → HTTP 代理」或模拟器的「接入抓包」中打开开关。无需输入域名，首次使用按系统提示授权。PacketEmu 临时为 Mac 当前主网络设置自动代理，来源选「系统代理 · Mac 与模拟器」。遵循系统代理的 Mac 与模拟器应用都会受影响，包括已启用的调试规则。仅限已获授权的环境。回环地址直连。忽略系统代理的应用不会接入。
- 如只需调试指定站点，点「按域名接入」，选择 Mac 当前使用的网络服务，填写获准调试的完整域名，确认后再打开目标应用。此模式临时配置 Mac 自动代理，只匹配列出的域名及本地测试域名。Mac 和其他模拟器对这些域名的访问会一起显示在「系统代理 · Mac 与模拟器」。已有代理启用时请选择专用端口。
- 查看 HTTPS 前，点「安装 HTTPS 证书」并确认，仅向所选模拟器添加调试根证书。点「测试 HTTP」或「测试 HTTPS」从模拟器内发起本地请求，再点「查看抓包」。专用端口测试只验证代理和证书，目标应用仍需配置该端口。启用全局抓包或按域名接入后，测试会改用系统代理。
- 关闭全局开关、点「还原系统代理」、停止抓包或退出时会还原自动代理设置。异常退出后会在下次启动时尝试恢复。若系统拒绝操作，请检查 Mac 对应网络服务的自动代理设置。

![iPhone 17 Pro 模拟器接入抓包示例，包含专用端口、全局抓包、证书安装和连接测试](docs/screenshots/ios-capture.png)

## 网络调试

| 入口 | 用法 |
| --- | --- |
| HTTP 代理 | 接入运行中的设备，或把 Mac 测试客户端的 HTTP 和 HTTPS 代理设为 `127.0.0.1:8899`。可在偏好设置中另启 SOCKS5 |
| 模拟器 PCAP | 采集指定虚拟设备的原始网络包 |
| 电脑网卡 | 经 macOS 授权后调用系统 tcpdump，采集指定网卡或全部网卡的流量 |
| 导入 PCAP | 打开已有的 PCAP 或 PCAPNG 文件，无需启动模拟器 |

- **HTTPS** 在专用测试设备的「…」菜单中选择「安装 HTTPS 用户证书」，按提示完成安装后重启目标应用。客户端须使用代理并信任该证书。拒绝证书的连接可能只显示 TLS 错误或加密直通记录。原始抓包不会解密 HTTPS。
- **查看与对比** 支持 JSON 格式化和折叠树、请求头、URL 参数、WebSocket 消息、SSE 与 NDJSON 流式预览，以及 gRPC 原始内容。
- **搜索全部记录** 左框筛选域名、路径和方法，右框搜索已保留的请求与响应正文、请求头、响应头和解码后的 URL 参数。两个条件可叠加。列表和树形视图只保留匹配记录，点击记录可定位高亮内容。右框按 Esc 清空。
- **收藏请求** 点击详情星标或右击单条记录，再用「收藏」筛选。同接口的其他记录不会自动收藏。星标与本次记录一起保留在内存中，清空列表、记录被淘汰或退出后消失。旧版接口收藏不会套用到新记录。
- **来源筛选** 上方下拉框选择要接入代理的设备，下方「所有来源」按记录的来源标签过滤列表。若缺少请求，先选「所有来源」查看记录上的标签。使用系统代理的流量会归到「系统代理 · Mac 与模拟器」。
- **右键重载** 在列表、树形视图的单条请求、请求标签或详情上右击「重载 · 重新请求」。代理须处于运行状态，完整的二进制请求也可以重发。重发会移除常见认证头，非只读请求另需确认。
- **全局代理规则** 在「偏好设置」独立开关 Map Remote、Map Local 和 Break，也可以在「网络抓包 → 规则」中管理。右击 HTTP 请求可预填规则。开关立即生效，按每组从上到下第一条启用的匹配规则处理。来源主机必填，路径留空匹配整个主机，末尾星号匹配前缀。查询参数留空时匹配任意参数，否则按原始字符串比较。规则和本地响应以明文保存在数据目录的 `rules.json`，保存前请检查敏感内容。
- **Map Remote** 指定转发目标，路径或查询留空时沿用原值，目标路径末尾的星号替换为来源匹配后的剩余路径。跨站转发移除常见认证头，正文、自定义头和查询参数仍可能含有敏感信息。
- **Map Local** 右击时优先填入原响应，若有请求正文也可切换为原请求。JSON 自动排版，二进制使用 Base64。内容截断时需要补全。可以编辑状态码、Content-Type 和正文，也可点「大窗口编辑」。本地响应优先于转发，命中时不访问原站。
- **Break** 选择发送前、返回前或两阶段。可修改路径、查询参数、头、文本正文或响应状态码，也可中止或原样放行。关闭编辑窗后，从「断点」按钮继续处理。每个代理最多同时暂停 24 个阶段，等待 120 秒后自动放行，客户端可能更早超时。流式正文不暂停，二进制或过大的正文不可编辑。规则仅处理代理可见的 HTTP 流量。
- **调整分栏** 点击侧栏边缘箭头或按 ⌘\ 收起和展开导航。拖动列表与详情之间的竖线，双击恢复均分。列表和树形视图共用当前宽度。
- **搜索详情** 选中记录后按 ⌘F，在右侧搜索当前视图和 URL。按 Enter 或 ⇧Enter 在匹配项间跳转，Esc 清空。JSON 结构会自动展开命中项的路径。每个请求标签独立记忆关键词，⌘⇧F 仍可搜索左侧列表。
- **编辑参数** 在「编辑重发」里逐行增删 URL 参数、请求头和 `application/x-www-form-urlencoded` 表单字段。可切换原文核对编码。未修改的参数保留原始写法，修改后会重新编码。请求头按行勾选「URL 编码」。JSON 正文仍可在文本框中编辑并格式化。
- **复制与重发** 「复制 cURL」导出单行命令，不会自动发送。请求声明接受压缩时，由本机 cURL 协商压缩格式并解压响应。「编辑重发」支持修改文本请求并发往原站。重发会移除常见认证头，URL、正文或自定义头里仍可能有敏感数据。

### 用 Map Local 模拟接口响应

右击一条请求，选择「Map Local」。例如把下图的 `bookmarked` 改成 `false`，打开「启用此规则」和「启用 Map Local」并保存。让应用再次发起同一请求，就能检查未收藏状态，无需准备本地文件。

![Map Local 自动填入示例请求的匹配条件与格式化响应](docs/screenshots/map-local.png)

### 数据与隐私

仅调试自己拥有或已获授权的应用与流量。请勿在调试镜像中使用敏感账号，分享 cURL、日志或抓包文件前请移除凭据。只有主动选择全局抓包或按域名接入才会配置 Mac 自动代理。不会向 Mac 钥匙串安装证书。

设备、私有 SDK、证书、日志和抓包文件位于 `~/Library/Application Support/PacketEmu/`。代理会话列表只保留在内存中，最多 2,500 条或约 64 MiB，每侧正文预览上限 256 KiB。退出应用会清空会话列表，已保存的 PCAP 文件仍保留。

## 从源码构建

在 Apple 芯片 Mac 上安装 Xcode 命令行工具和 JDK 17 或 21，然后在项目根目录运行：

```sh
./build.sh          # 编译并启动，也可写成 ./build.sh run
./build.sh build    # 强制重新编译 dist/PacketEmu.app，不启动
./build.sh dmg      # 生成 dist/PacketEmu-<版本>.dmg，不启动
```

若 dist/PacketEmu.app 正在运行，打包 DMG 时新版应用会放在 dist/版本号/ 下，保留现有会话。首次构建需要联网。脚本优先使用本机的 uv、Python 3.12 和 Zig 0.13.0，缺少的工具会下载到 `build/`，其中安装 uv 需要 `python3 -m pip`。Python 依赖安装在 `build/venv/`。可设置 `ZIG` 指向编译器、`JAVA_HOME` 指向 JDK 目录。

源码未变且 App 签名校验通过时，`run` 和 `dmg` 会复用现有 App。需要重新编译时，请先按 ⌘Q 退出 PacketEmu。打开 DMG 后可将 App 拖到「Applications」安装。

### 手动构建与测试

如需手动管理工具链，请准备 Python 3.12 和 Zig 0.13.0。前端测试另需 Node.js，原生键盘测试需在登录的 macOS 图形会话中运行。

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
| [packetemu/](packetemu/) | Python 本地服务、模拟器管理、镜像安装、抓包和请求导出 |
| [scripts/](scripts/) | 构建、校验、依赖清单与第三方声明 |
| [tests/](tests/) | Python、Node.js 和 Swift 回归测试 |

运行 `python -m scripts.catalog` 可更新提交到仓库的离线镜像目录。实际下载地址、校验值和许可来自 Google 官方目录。

## 第三方组件

[Android SDK](https://developer.android.com/studio/terms) 组件在用户确认许可后下载。独立 QEMU 的 Android 13 还会下载 [ReDroid](https://github.com/remote-android/redroid-doc) 文件系统。桌面应用使用 [QEMU](https://www.qemu.org/)、[mitmproxy](https://mitmproxy.org/) 和 [Lucide 图标](frontend/LUCIDE-LICENSE.txt)。依赖版本与来源见 [构建清单](scripts/bottles.json) 和 [Python 依赖](requirements.txt)，构建后的第三方声明位于 `Contents/Resources/Notices`。分发前请核对各组件许可及相应源码提供要求。
