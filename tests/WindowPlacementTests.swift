import CoreGraphics

@main
struct WindowPlacementTests {
  static func main() {
    let main = CGRect(x: 0, y: 0, width: 1920, height: 1055)
    let right = CGRect(x: 1920, y: 74, width: 1920, height: 1006)
    let left = CGRect(x: -1920, y: 0, width: 1920, height: 1055)
    let pixel = CGRect(x: 2898, y: 108, width: 492, height: 946)
    let restore = WindowPlacement.restore
    let wide = WindowPlacement.rotated(pixel, visible: right, chrome: 72, ratio: 960.0 / 540.0)
    precondition(right.contains(wide))
    precondition(wide.size == CGSize(width: 874, height: 564))
    let portrait = WindowPlacement.rotated(wide, visible: right, chrome: 72, ratio: 540.0 / 960.0)
    precondition(right.contains(portrait))
    precondition(portrait.size == pixel.size)
    precondition(restore(pixel, [main, right]) == pixel)
    precondition(restore(pixel, [right, main]) == pixel)
    precondition(restore(pixel, [main]) == nil)
    precondition(
      restore(pixel.offsetBy(dx: -3840, dy: 0), [main, left]) == pixel.offsetBy(dx: -3840, dy: 0))
    precondition(restore(.zero, [main]) == nil)
    precondition(
      restore(CGRect(x: 1850, y: 0, width: 492, height: 946), [main, right])
        == CGRect(x: 1920, y: 74, width: 492, height: 946))
    precondition(restore(CGRect(x: 0, y: -200, width: 3000, height: 1600), [main]) == main)
    print(
      "PASS: identical displays, changed order, disconnection, negative origin, invalid, straddling, oversized"
    )
  }
}
