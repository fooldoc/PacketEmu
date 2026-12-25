import CoreGraphics

enum WindowPlacement {
  // Keep the current scale and screen when the guest rotates. Only the image
  // rotates, not the height of the title bar or the bottom controls.
  static func rotated(_ frame: CGRect, visible: CGRect, chrome: CGFloat, ratio: CGFloat) -> CGRect {
    let w = min(
      frame.height - chrome, frame.width * ratio, visible.width, (visible.height - chrome) * ratio)
    let width = min(visible.width, max(260, w.rounded()))
    let height = min(visible.height, max(230, (w / ratio + chrome).rounded()))
    return CGRect(
      x: min(max(visible.minX, (frame.midX - width / 2).rounded()), visible.maxX - width),
      y: min(max(visible.minY, (frame.midY - height / 2).rounded()), visible.maxY - height),
      width: width, height: height)
  }

  static func restore(_ frame: CGRect, visibleFrames: [CGRect]) -> CGRect? {
    guard frame.width >= 260, frame.height >= 230,
      [frame.minX, frame.minY, frame.width, frame.height].allSatisfy({ $0.isFinite })
    else { return nil }
    let visible = visibleFrames.filter { $0.width >= 260 && $0.height >= 230 }
    func overlap(_ rect: CGRect) -> CGFloat {
      let part = rect.intersection(frame)
      return part.isNull ? 0 : part.width * part.height
    }
    guard let screen = visible.max(by: { overlap($0) < overlap($1) }), overlap(screen) > 0 else {
      return nil
    }
    let w = min(frame.width, screen.width)
    let h = min(frame.height, screen.height)
    return CGRect(
      x: min(max(frame.minX, screen.minX), screen.maxX - w),
      y: min(max(frame.maxY - h, screen.minY), screen.maxY - h),
      width: w, height: h)
  }
}
