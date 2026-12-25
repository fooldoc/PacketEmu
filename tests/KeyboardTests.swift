import Cocoa

// The input view does not require a WebView or a running device in this test.
final class Desktop {
  var screens: [String: ScreenWindow] = [:]
  var quitting = false
  func send(_ message: [String: Any]) {}
}

@main
struct KeyboardTests {
  static func main() {
    _ = NSApplication.shared
    let view = TouchSurface(frame: NSRect(x: 0, y: 0, width: 540, height: 960))
    precondition(view.inputContext != nil && view.inputContext === view.inputContext)
    var sent = [[String: Any]]()
    view.gesture = { sent.append($0) }
    let unset = NSRange(location: NSNotFound, length: 0)
    view.setMarkedText(
      "youxi", selectedRange: NSRange(location: 5, length: 0), replacementRange: unset)
    precondition(view.hasMarkedText() && sent.isEmpty)
    view.insertText(NSAttributedString(string: "游戏"), replacementRange: unset)
    precondition(sent.count == 1 && (sent.last?["text"] as? String) == "游戏")
    precondition(!view.hasMarkedText())
    view.insertText("1234")
    precondition(sent.count == 2 && (sent.last?["text"] as? String) == "1234")
    view.setMarkedText(
      "ka", selectedRange: NSRange(location: 2, length: 0), replacementRange: unset)
    view.unmarkText()
    precondition(sent.count == 2)
    for (code, key) in [
      (51, "delete"), (123, "left"), (124, "right"), (36, "enter"), (76, "enter"), (53, "back"),
    ] {
      let ev = NSEvent.keyEvent(
        with: .keyDown, location: .zero, modifierFlags: [], timestamp: 0, windowNumber: 0,
        context: nil, characters: "", charactersIgnoringModifiers: "", isARepeat: false,
        keyCode: UInt16(code))!
      view.keyDown(with: ev)
      precondition((sent.last?["key"] as? String) == key)
    }
    precondition(sent.count == 8)
    print(
      "PASS: marked text, committed Unicode, plain insert, cancel, delete, arrows, return, escape")
  }
}
