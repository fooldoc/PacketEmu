import AppKit

let directory = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
func color(_ hex: Int) -> NSColor {
  NSColor(
    srgbRed: CGFloat(hex >> 16) / 255, green: CGFloat((hex >> 8) & 255) / 255,
    blue: CGFloat(hex & 255) / 255, alpha: 1)
}
for unit in [16, 32, 128, 256, 512] {
  for scale in [1, 2] {
    let dim = unit * scale
    let bitmap = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: dim, pixelsHigh: dim, bitsPerSample: 8, samplesPerPixel: 4,
      hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    let context = NSGraphicsContext(bitmapImageRep: bitmap)!
    NSGraphicsContext.current = context
    context.cgContext.scaleBy(x: CGFloat(dim) / 1024, y: CGFloat(dim) / 1024)
    let base = NSBezierPath(
      roundedRect: NSRect(x: 90, y: 90, width: 844, height: 844), xRadius: 196, yRadius: 196)
    NSGraphicsContext.saveGraphicsState()
    let shadow = NSShadow()
    shadow.shadowBlurRadius = CGFloat(dim) * 0.023
    shadow.shadowOffset = NSSize(width: 0, height: -CGFloat(dim) * 0.016)
    shadow.shadowColor = NSColor.black.withAlphaComponent(0.28)
    shadow.set()
    color(0x101622).setFill()
    base.fill()
    NSGraphicsContext.restoreGraphicsState()
    NSGradient(colors: [color(0x0d121c), color(0x1b2b39)])!.draw(in: base, angle: 70)
    base.lineWidth = 3
    color(0x2c4353).setStroke()
    base.stroke()
    func facet(_ points: [[Int]], _ low: Int, _ high: Int) {
      let path = NSBezierPath()
      for (i, p) in points.enumerated() {
        let point = NSPoint(x: p[0], y: 1024 - p[1])
        if i == 0 { path.move(to: point) } else { path.line(to: point) }
      }
      path.close()
      NSGradient(colors: [color(low), color(high)])!.draw(in: path, angle: 65)
    }
    facet([[226, 363], [512, 210], [798, 363], [512, 514]], 0x47d9b8, 0x89ffde)
    facet([[226, 431], [473, 560], [473, 826], [226, 689]], 0x24a897, 0x4be6c1)
    facet([[549, 560], [798, 431], [798, 605], [549, 738]], 0x137d83, 0x22bbae)
    NSGraphicsContext.current = nil
    try bitmap.representation(using: .png, properties: [:])!.write(
      to: directory.appendingPathComponent(
        "icon_\(unit)x\(unit)" + (scale == 2 ? "@2x" : "") + ".png"))
  }
}
