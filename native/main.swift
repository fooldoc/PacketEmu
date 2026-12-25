import Cocoa
import UniformTypeIdentifiers
import WebKit

class DragArea: NSView {
  override var mouseDownCanMoveWindow: Bool { true }
  override func mouseDown(with event: NSEvent) {
    if event.clickCount == 2 { window?.zoom(self) } else { window?.performDrag(with: event) }
  }
}
final class Desktop: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler,
  NSWindowDelegate
{
  var window: NSWindow!
  var view: WKWebView!
  let worker = Process(), input = Pipe(), output = Pipe()
  let writeQueue = DispatchQueue(label: "pe.send")
  let serviceClosed = DispatchSemaphore(value: 0)
  let assets = Bundle.main.resourceURL!.appendingPathComponent("frontend")
  var quitting = false
  var granted = Set<String>()
  var screens = [String: ScreenWindow]()

  // Multiple devices belong to a single manager. A second manager must never
  // interpret the first one's live proxy settings as leftovers from a crash.
  private var dataLock: Int32 = -1
  private func claimDataDirectory() -> Bool {
    if ProcessInfo.processInfo.environment["PACKETEMU_HOME"] == nil,
      let id = Bundle.main.bundleIdentifier,
      NSRunningApplication.runningApplications(withBundleIdentifier: id).contains(where: {
        $0.processIdentifier != ProcessInfo.processInfo.processIdentifier && !$0.isTerminated
      })
    {
      return false
    }
    do {
      try FileManager.default.createDirectory(
        at: dataDirectory, withIntermediateDirectories: true,
        attributes: [.posixPermissions: 0o700])
    } catch { return false }
    let path = dataDirectory.appendingPathComponent("manager.lock").path
    dataLock = open(path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0o600)
    return dataLock >= 0 && flock(dataLock, LOCK_EX | LOCK_NB) == 0
  }

  func applicationDidFinishLaunching(_ notification: Notification) {
    createMenu()
    guard claimDataDirectory() else {
      showError("无法独占设备目录。若 PacketEmu 已在运行，请在原窗口中多开设备。切换版本前请先退出旧版。")
      NSApp.terminate(nil)
      return
    }
    let config = WKWebViewConfiguration()
    config.websiteDataStore = .nonPersistent()
    config.userContentController.add(self, name: "desktop")
    view = WKWebView(frame: .zero, configuration: config)
    view.navigationDelegate = self
    view.setValue(false, forKey: "drawsBackground")
    window = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 1220, height: 800),
      styleMask: [.titled, .resizable, .miniaturizable, .closable, .fullSizeContentView],
      backing: .buffered, defer: false)
    window.title = "PacketEmu"
    window.titlebarAppearsTransparent = true
    window.titleVisibility = .hidden
    window.minSize = NSSize(width: 1000, height: 664)
    window.delegate = self
    window.isReleasedWhenClosed = false
    window.backgroundColor = NSColor(calibratedRed: 0.067, green: 0.078, blue: 0.102, alpha: 1)
    window.appearance = NSAppearance(named: .darkAqua)
    let box = window.contentView!
    view.frame = box.bounds
    view.autoresizingMask = [.width, .height]
    box.addSubview(view)
    let drag = DragArea(
      frame: NSRect(x: 0, y: box.bounds.height - 30, width: box.bounds.width, height: 30))
    drag.autoresizingMask = [.width, .minYMargin]
    box.addSubview(drag)
    window.center()
    if let saved = UserDefaults.standard.string(forKey: "PacketEmu.mainFrame"),
      let rect = WindowPlacement.restore(
        NSRectFromString(saved),
        visibleFrames: NSScreen.screens.map({ $0.visibleFrame })),
      rect.width >= window.minSize.width, rect.height >= window.minSize.height
    {
      window.setFrame(rect, display: false)
    } else {
      _ = window.setFrameUsingName("PacketEmuMain")
    }
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
    worker.executableURL = Bundle.main.resourceURL!.appendingPathComponent(
      "PacketEngine/PacketEngine")
    worker.standardInput = input
    worker.standardOutput = output
    worker.currentDirectoryURL = Bundle.main.resourceURL!
    var env = ProcessInfo.processInfo.environment
    env["LANG"] = "en_US.UTF-8"
    env["PACKETEMU_ENGINE"] = Bundle.main.resourceURL!.appendingPathComponent("Virtualization").path
    env["LC_ALL"] = "en_US.UTF-8"
    worker.environment = env
    do { try worker.run() } catch {
      showError(error.localizedDescription)
      return
    }
    DispatchQueue.global(qos: .userInitiated).async { [weak self] in
      guard let me = self else { return }
      var buffer = Data()
      while true {
        let data = me.output.fileHandleForReading.availableData
        if data.isEmpty { break }
        buffer.append(data)
        while let pos = buffer.firstIndex(of: 10) {
          let line = Data(buffer[..<pos])
          buffer.removeSubrange(...pos)
          if let msg = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
            DispatchQueue.main.async { me.receive(msg) }
          }
        }
      }
      // The worker closes stdout only after restoring proxies and stopping its guests.
      me.serviceClosed.signal()
      DispatchQueue.main.async {
        if !me.quitting { me.showError("运行服务意外停止，请重新打开 PacketEmu。") }
      }
    }
    view.loadFileURL(assets.appendingPathComponent("index.html"), allowingReadAccessTo: assets)
  }

  func showError(_ text: String) {
    let alert = NSAlert()
    alert.messageText = text
    alert.runModal()
  }
  func createMenu() {
    let bar = NSMenu()
    let app = NSMenu()
    bar.addItem(withTitle: "PacketEmu", action: nil, keyEquivalent: "").submenu = app
    app.addItem(
      withTitle: "关于 PacketEmu", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
      keyEquivalent: "")
    app.addItem(.separator())
    app.addItem(
      withTitle: "隐藏 PacketEmu", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
    app.addItem(
      withTitle: "退出 PacketEmu", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    let edit = NSMenu(title: "编辑")
    bar.addItem(withTitle: "编辑", action: nil, keyEquivalent: "").submenu = edit
    for (s, a, k) in [
      ("撤销", "undo:", "z"), ("剪切", "cut:", "x"), ("复制", "copy:", "c"), ("粘贴", "paste:", "v"),
      ("全选", "selectAll:", "a"),
    ] {
      edit.addItem(withTitle: s, action: Selector(a), keyEquivalent: k)
    }
    let win = NSMenu(title: "窗口")
    bar.addItem(withTitle: "窗口", action: nil, keyEquivalent: "").submenu = win
    win.addItem(
      withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
    win.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    NSApp.mainMenu = bar
  }
  func webView(
    _ v: WKWebView, decidePolicyFor a: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    guard
      a.request.url?.standardizedFileURL
        == assets.appendingPathComponent("index.html").standardizedFileURL
    else {
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }
  func receive(_ msg: [String: Any]) {
    guard !quitting else { return }
    if let id = msg["id"] as? Int, id <= 0 {
      if id == 0 {
        if let error = msg["error"] as? String { receive(["event": "notice", "data": error]) }
      }
      return
    }
    guard let data = try? JSONSerialization.data(withJSONObject: msg),
      let raw = String(data: data, encoding: .utf8)
    else { return }
    // Pass one UTF-8 string. Do not marshal hundreds of nested catalog entries via WebKit.
    view.callAsyncJavaScript(
      "window.receive(JSON.parse(raw))", arguments: ["raw": raw], in: nil, in: .page
    ) { [weak self] result in
      if case .failure(let error) = result {
        NSLog("PacketEmu UI delivery error %ld", (error as NSError).code)
        if let id = msg["id"] as? Int, id > 0 {
          self?.view.callAsyncJavaScript(
            "window.receive({id:id,error:'界面通信中断，请重试'})", arguments: ["id": id], in: nil, in: .page,
            completionHandler: nil)
        }
      }
    }
  }
  func send(_ msg: [String: Any]) {
    guard var data = try? JSONSerialization.data(withJSONObject: msg) else { return }
    data.append(10)
    let bytes = data
    writeQueue.async { [weak self] in
      do { try self?.input.fileHandleForWriting.write(contentsOf: bytes) } catch {
        if let id = msg["id"] as? Int {
          DispatchQueue.main.async { self?.receive(["id": id, "error": "服务连接已断开"]) }
        }
      }
    }
  }
  func userContentController(_ controller: WKUserContentController, didReceive m: WKScriptMessage) {
    guard m.frameInfo.isMainFrame, m.frameInfo.request.url?.isFileURL == true,
      let msg = m.body as? [String: Any], let i = msg["id"] as? Int,
      let action = msg["action"] as? String
    else { return }
    let p = msg["p"] as? [String: Any] ?? [:]
    switch action {
    case "show", "closeScreen":
      guard let name = p["name"] as? String,
        name.range(of: "^[a-zA-Z0-9][a-zA-Z0-9_-]{0,27}$", options: .regularExpression) != nil
      else {
        receive(["id": i, "error": "无效设备名称"])
        return
      }
      if action == "show" {
        guard let w = p["width"] as? Int, let h = p["height"] as? Int, w > 0, h > 0, w <= 2048,
          h <= 2048
        else {
          receive(["id": i, "error": "无效设备尺寸"])
          return
        }
        if screens[name] == nil {
          screens[name] = ScreenWindow(self, name, w, h, directTouch: p["engine"] as? String == "google")
        }
        if p["background"] as? Bool == true || !NSApp.isActive {
          screens[name]?.window.order(.below, relativeTo: window.windowNumber)
        } else {
          screens[name]?.window.makeKeyAndOrderFront(nil)
        }
        screens[name]?.refresh()
      } else {
        screens[name]?.window.close()
      }
      receive(["id": i, "value": true])
    case "pick":
      let picker = NSOpenPanel()
      let kind = p["kind"] as? String
      if kind == "ios" || kind == "xcode" {
        picker.allowedContentTypes = [.applicationBundle]
        picker.message = kind == "ios" ? "选择为 iOS Simulator 编译的 .app" : "选择 Xcode.app"
      } else {
        let endings = kind == "apk" ? ["apk"] : ["pcap", "pcapng", "cap"]
        picker.allowedContentTypes = endings.compactMap { UTType(filenameExtension: $0) }
      }
      picker.canChooseDirectories = false
      picker.allowsMultipleSelection = false
      picker.beginSheetModal(for: window) { result in
        let path = result == .OK ? picker.url?.path ?? "" : ""
        if !path.isEmpty { self.granted.insert(path) }
        self.receive(["id": i, "value": path])
      }
    case "copy":
      NSPasteboard.general.clearContents()
      guard NSPasteboard.general.setString(p["text"] as? String ?? "", forType: .string) else {
        receive(["id": i, "error": "写入剪贴板失败，请重试"])
        return
      }
      receive(["id": i, "value": true])
    case "reveal":
      let path = URL(fileURLWithPath: p["path"] as? String ?? "").resolvingSymlinksInPath()
      let root = dataDirectory.resolvingSymlinksInPath()
      if path.path == root.path || path.path.hasPrefix(root.path + "/")
        || granted.contains(path.path)
      {
        if path.hasDirectoryPath {
          NSWorkspace.shared.open(path)
        } else {
          NSWorkspace.shared.activateFileViewerSelecting([path])
        }
      }
      receive(["id": i, "value": true])
    default:
      if let path = p["path"] as? String, !granted.contains(path) {
        receive(["id": i, "error": "请先通过文件选择器授权文件"])
        return
      }
      send(msg)
    }
  }
  private func rememberMainWindow() {
    guard let window, !window.isMiniaturized, !window.styleMask.contains(.fullScreen) else {
      return
    }
    UserDefaults.standard.set(NSStringFromRect(window.frame), forKey: "PacketEmu.mainFrame")
  }
  func windowWillClose(_ notification: Notification) { rememberMainWindow() }
  func windowWillMiniaturize(_ notification: Notification) { rememberMainWindow() }
  func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool
  {
    guard !quitting else { return false }
    window.makeKeyAndOrderFront(nil)
    return true
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    !quitting
  }
  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    // AppKit can ask again after the Quit Apple event has already been approved.
    // The cleanup below is synchronous and must run only once.
    if quitting { return .terminateNow }
    if !worker.isRunning { return .terminateNow }
    quitting = true
    rememberMainWindow()
    for screen in screens.values {
      screen.saveFrame()
      screen.timer?.invalidate()
      screen.window.orderOut(nil)
    }
    window.orderOut(nil)
    send(["action": "quit"])
    writeQueue.async { try? self.input.fileHandleForWriting.close() }
    // The pipe reader runs independently. Don't dispatch nested AppKit events
    // while waiting for the guests to shut down and restore their proxies.
    if serviceClosed.wait(timeout: .now() + .seconds(35)) == .timedOut && worker.isRunning {
      worker.terminate()
    }
    return .terminateNow
  }
}
let app = NSApplication.shared
let desktop = Desktop()
app.delegate = desktop
app.setActivationPolicy(.regular)
app.run()
