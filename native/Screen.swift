import Cocoa

final class TouchSurface: NSImageView, NSTextInputClient {
  var gesture: (([String: Any]) -> Void)?
  var origin: [CGFloat]?
  var began: TimeInterval = 0
  var directTouch = false
  private var lastMove: TimeInterval = 0
  var ratio: CGFloat = 1
  private var marked = ""
  // NSImageView does not create a text input context for this custom surface.
  // AppKit activates the context when the device view becomes first responder.
  private lazy var keyboardContext = NSTextInputContext(client: self)
  override var inputContext: NSTextInputContext? { keyboardContext }
  private var selection = NSRange(location: 0, length: 0)
  private var anchor = NSPoint(x: 24, y: 40)
  override var acceptsFirstResponder: Bool { true }
  override var mouseDownCanMoveWindow: Bool { false }
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

  func point(_ event: NSEvent, clamp: Bool) -> [CGFloat]? {
    let pt = convert(event.locationInWindow, from: nil)
    let width = min(bounds.width, bounds.height * ratio)
    let height = width / ratio
    guard width > 0 && height > 0 else { return nil }
    let x = (pt.x - (bounds.width - width) / 2) / width
    let y = (pt.y - (bounds.height - height) / 2) / height
    if !clamp && (x < 0 || x > 1 || y < 0 || y > 1) { return nil }
    return [max(0, min(1, x)), max(0, min(1, isFlipped ? y : 1 - y))]
  }
  override func mouseDown(with e: NSEvent) {
    window?.makeFirstResponder(self)
    discardComposition()
    anchor = convert(e.locationInWindow, from: nil)
    began = e.timestamp
    origin = point(e, clamp: false)
    if directTouch, let p = origin { gesture?(["phase":"down", "point":p]) }
  }
  override func mouseDragged(with e: NSEvent) {
    if directTouch, origin != nil, e.timestamp - lastMove >= 0.012, let p = point(e, clamp: true) {
      lastMove = e.timestamp
      gesture?(["phase":"move", "point":p])
    }
  }
  override func mouseUp(with e: NSEvent) {
    defer { origin = nil }
    if let a = origin, let b = point(e, clamp: true) {
      if directTouch {
        gesture?(["phase":"up", "point":b])
        return
      }
      gesture?(["a": a, "b": b, "ms": Int((e.timestamp - began) * 1000), "landscape": ratio > 1])
    }
  }
  override func keyDown(with event: NSEvent) {
    // Let the active macOS input source compose its own marked text. Only
    // committed text is forwarded, never the phonetic spelling or candidates.
    if !hasMarkedText(), !event.modifierFlags.contains(.command),
      let key = Self.special[event.keyCode]
    {
      sendKey(key)
    } else if inputContext?.handleEvent(event) != true {
      interpretKeyEvents([event])
    }
  }
  private static let special: [UInt16: String] = [
    36: "enter", 76: "enter", 51: "delete", 117: "deleteForward", 48: "tab", 53: "back",
    123: "left", 124: "right", 125: "down", 126: "up", 115: "lineStart", 119: "lineEnd",
    116: "pageUp", 121: "pageDown",
  ]
  private func sendKey(_ key: String) { gesture?(["key": key]) }
  override func performKeyEquivalent(with event: NSEvent) -> Bool {
    if window?.firstResponder === self,
      event.modifierFlags.intersection([.command, .option, .control, .shift]) == .command
    {
      switch event.charactersIgnoringModifiers?.lowercased() {
      case "v":
        paste(nil)
        return true
      case "a":
        selectAll(nil)
        return true
      default: break
      }
    }
    return super.performKeyEquivalent(with: event)
  }
  override func doCommand(by selector: Selector) {
    let commands = [
      "deleteBackward:": "delete", "deleteForward:": "deleteForward",
      "insertNewline:": "enter", "insertTab:": "tab", "cancelOperation:": "back",
      "moveLeft:": "left", "moveRight:": "right", "moveUp:": "up", "moveDown:": "down",
      "moveToBeginningOfLine:": "lineStart", "moveToEndOfLine:": "lineEnd",
    ]
    if let key = commands[NSStringFromSelector(selector)] {
      if hasMarkedText() { discardComposition() } else { sendKey(key) }
    } else {
      super.doCommand(by: selector)
    }
  }
  @objc func paste(_ sender: Any?) {
    guard let value = NSPasteboard.general.string(forType: .string) else { return }
    discardComposition()
    insertText(value, replacementRange: NSRange(location: NSNotFound, length: 0))
  }
  override func selectAll(_ sender: Any?) {
    discardComposition()
    sendKey("selectAll")
  }
  private func plain(_ value: Any) -> String {
    (value as? NSAttributedString)?.string ?? (value as? String ?? "")
  }
  override func insertText(_ insertString: Any) {
    insertText(insertString, replacementRange: NSRange(location: NSNotFound, length: 0))
  }
  func insertText(_ string: Any, replacementRange: NSRange) {
    unmarkText()
    let text = plain(string)
    if !text.isEmpty { gesture?(["key": "text", "text": text]) }
  }
  func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
    marked = plain(string)
    selection = selectedRange
    needsDisplay = true
  }
  func unmarkText() {
    marked = ""
    selection = NSRange(location: 0, length: 0)
    needsDisplay = true
  }
  func discardComposition() {
    if hasMarkedText() {
      inputContext?.discardMarkedText()
      unmarkText()
    }
  }
  override func resignFirstResponder() -> Bool {
    discardComposition()
    return super.resignFirstResponder()
  }
  func hasMarkedText() -> Bool { !marked.isEmpty }
  func markedRange() -> NSRange {
    NSRange(location: marked.isEmpty ? NSNotFound : 0, length: marked.utf16.count)
  }
  func selectedRange() -> NSRange { selection }
  func validAttributesForMarkedText() -> [NSAttributedString.Key] { [] }
  func attributedSubstring(forProposedRange range: NSRange, actualRange: NSRangePointer?)
    -> NSAttributedString?
  {
    guard range.location != NSNotFound, range.location < marked.utf16.count else { return nil }
    let result = NSIntersectionRange(markedRange(), range)
    actualRange?.pointee = result
    return NSAttributedString(string: (marked as NSString).substring(with: result))
  }
  func characterIndex(for point: NSPoint) -> Int { NSNotFound }
  private var compositionRect: NSRect {
    let width = min(bounds.width - 16, max(90, CGFloat(marked.utf16.count * 14 + 24)))
    return NSRect(
      x: max(8, min(anchor.x, bounds.width - width - 8)),
      y: max(8, min(anchor.y + (isFlipped ? 18 : -48), bounds.height - 36)), width: width,
      height: 28)
  }
  func firstRect(forCharacterRange range: NSRange, actualRange: NSRangePointer?) -> NSRect {
    actualRange?.pointee = selectedRange()
    return window?.convertToScreen(convert(compositionRect, to: nil)) ?? .zero
  }
  override func draw(_ dirtyRect: NSRect) {
    super.draw(dirtyRect)
    guard hasMarkedText() else { return }
    let rect = compositionRect
    NSColor.windowBackgroundColor.withAlphaComponent(0.96).setFill()
    NSBezierPath(roundedRect: rect, xRadius: 6, yRadius: 6).fill()
    (marked as NSString).draw(
      in: rect.insetBy(dx: 9, dy: 5),
      withAttributes: [
        .font: NSFont.systemFont(ofSize: 14), .foregroundColor: NSColor.labelColor,
        .underlineStyle: NSUnderlineStyle.single.rawValue,
      ])
  }
}

final class ScreenWindow: NSObject, NSWindowDelegate {
  weak var owner: Desktop?
  let name: String
  let reader: FrameReader
  private let initialLandscape: Bool
  let window: NSWindow
  let surface = TouchSurface()
  var timer: Timer?
  var pending = false
  var failures = 0

  init(_ parent: Desktop, _ guest: String, _ width: Int, _ height: Int, directTouch: Bool = false) {
    owner = parent
    name = guest
    initialLandscape = width > height
    reader = FrameReader(name: guest, width: width, height: height, sequenced: directTouch)
    let size = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1200, height: 750)
    let scale = min(1, (size.height - 104) / CGFloat(height), size.width * 0.68 / CGFloat(width))
    let w = max(CGFloat(260), CGFloat(width) * scale)
    let h = CGFloat(height) * scale
    window = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: w, height: h + 44),
      styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false
    )
    super.init()
    window.title = guest
    window.delegate = self
    window.isReleasedWhenClosed = false
    window.minSize = NSSize(width: 260, height: 230)
    window.appearance = NSAppearance(named: .darkAqua)
    window.backgroundColor = NSColor(calibratedRed: 0.072, green: 0.085, blue: 0.113, alpha: 1)
    surface.ratio = CGFloat(width) / CGFloat(height)
    surface.directTouch = directTouch
    surface.imageScaling = .scaleProportionallyUpOrDown
    surface.imageAlignment = .alignCenter
    surface.gesture = { [weak self] args in self?.control(args) }
    let box = window.contentView!
    surface.frame = NSRect(x: 0, y: 44, width: w, height: h)
    surface.autoresizingMask = [.width, .height]
    box.addSubview(surface)
    let strip = NSStackView()
    strip.orientation = .horizontal
    strip.alignment = .centerY
    strip.distribution = .fillEqually
    strip.spacing = 4
    strip.frame = NSRect(x: 8, y: 6, width: w - 16, height: 32)
    strip.autoresizingMask = [.width, .maxYMargin]
    for (key, label, symbol) in [
      ("back", "返回", "chevron.left"), ("home", "主屏幕", "circle"),
      ("recent", "最近任务", "square.on.square"), ("text", "输入文本", "keyboard"),
      ("power", "电源", "power"),
    ] {
      let item = NSButton(
        image: NSImage(systemSymbolName: symbol, accessibilityDescription: label)!, target: self,
        action: #selector(click(_:)))
      item.identifier = NSUserInterfaceItemIdentifier(key)
      item.isBordered = false
      item.toolTip = label
      item.contentTintColor = NSColor(calibratedRed: 0.74, green: 0.87, blue: 0.86, alpha: 1)
      strip.addArrangedSubview(item)
      item.heightAnchor.constraint(equalToConstant: 32).isActive = true
    }
    box.addSubview(strip)
    window.initialFirstResponder = surface
    window.makeFirstResponder(surface)
    window.center()
    let count = CGFloat(parent.screens.count)
    if count > 0 {
      window.setFrameOrigin(
        NSPoint(
          x: min(window.frame.minX + count * (w + 12), size.width - w - 18), y: window.frame.minY))
    }
    // AppKit can remap an autosaved frame onto the main display when two
    // screens have the same dimensions. Keep the global desktop coordinates.
    if let saved = UserDefaults.standard.string(forKey: frameKey),
      let restored = WindowPlacement.restore(
        NSRectFromString(saved), visibleFrames: NSScreen.screens.map({ $0.visibleFrame }))
    {
      window.setFrame(restored, display: false)
    } else {
      _ = window.setFrameUsingName("PacketEmuDevice-" + name)
    }
    timer = Timer(timeInterval: 1.0 / (directTouch ? 60.0 : 24.0), repeats: true) { [weak self] _ in
      self?.refresh()
    }
    RunLoop.main.add(timer!, forMode: .common)
  }
  func refresh() {
    guard !pending, window.isVisible, !window.isMiniaturized, owner?.quitting == false else {
      return
    }
    pending = true
    reader.read { [weak self] picture, ok in
      guard let self else { return }
      self.pending = false
      self.failures = ok ? 0 : self.failures + 1
      if self.failures > 48 {
        self.window.close()
        return
      }
      if let picture {
        self.orient(width: picture.width, height: picture.height)
        self.surface.image = NSImage(
          cgImage: picture, size: NSSize(width: picture.width, height: picture.height))
      }
    }
  }
  private func orient(width: Int, height: Int) {
    let ratio = CGFloat(width) / CGFloat(height)
    guard ratio != surface.ratio else { return }
    if surface.directTouch, let p = surface.origin {
      surface.gesture?(["phase":"up", "point":p])
    }
    surface.origin = nil
    surface.discardComposition()
    saveFrame()
    surface.ratio = ratio
    guard !window.styleMask.contains(.fullScreen), !window.inLiveResize,
      let visible = window.screen?.visibleFrame
    else { return }
    let chrome = window.frame.height - surface.bounds.height
    let target = WindowPlacement.rotated(
      window.frame, visible: visible, chrome: chrome, ratio: ratio)
    var frame = target
    if let saved = UserDefaults.standard.string(forKey: frameKey),
      let restored = WindowPlacement.restore(NSRectFromString(saved), visibleFrames: [visible])
    {
      // Keep each orientation's preferred size without jumping to another display.
      frame =
        WindowPlacement.restore(
          CGRect(
            x: target.midX - restored.width / 2, y: target.midY - restored.height / 2,
            width: restored.width, height: restored.height), visibleFrames: [visible]) ?? target
    }
    window.setFrame(frame, display: true, animate: false)
  }
  func control(_ args: [String: Any]) {
    var params = args
    params["name"] = name
    owner?.send(["id": 0, "action": "input", "p": params])
  }
  @objc func click(_ button: NSButton) {
    guard let key = button.identifier?.rawValue else { return }
    window.makeFirstResponder(surface)
    if key != "text" {
      control(["key": key])
      return
    }
    let box = NSAlert()
    box.messageText = "发送到当前输入框"
    box.informativeText = "支持中文、英文和符号。也可以点设备中的输入框，直接打字或按 ⌘V 粘贴。"
    let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 290, height: 24))
    box.accessoryView = input
    box.window.initialFirstResponder = input
    box.addButton(withTitle: "发送")
    box.addButton(withTitle: "取消")
    box.beginSheetModal(for: window) { [weak self] res in
      if res == .alertFirstButtonReturn {
        self?.control(["key": "text", "text": input.stringValue])
      }
      if let self { self.window.makeFirstResponder(self.surface) }
    }
  }
  private var frameKey: String {
    let prefix =
      (surface.ratio > 1) == initialLandscape ? "PacketEmu.deviceFrame." : "PacketEmu.rotatedFrame."
    return prefix + name
  }
  func saveFrame() {
    guard !window.styleMask.contains(.fullScreen), !window.isMiniaturized else { return }
    UserDefaults.standard.set(NSStringFromRect(window.frame), forKey: frameKey)
  }
  func windowWillMiniaturize(_ notification: Notification) { saveFrame() }
  func windowWillClose(_ notification: Notification) {
    saveFrame()
    timer?.invalidate()
    owner?.screens.removeValue(forKey: name)
  }
}
