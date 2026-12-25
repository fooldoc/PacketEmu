import Cocoa
import Darwin

let dataDirectory =
  ProcessInfo.processInfo.environment["PACKETEMU_HOME"].map { URL(fileURLWithPath: $0) }
  ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
    "Library/Application Support/PacketEmu")

// Read a locked RGBA frame (Google or QEMU API 33) or the reserved RGB565 scanout (API 23/24).
final class FrameReader {
  private let path: String
  private let rgbaPath: String
  private let width: Int
  private let height: Int
  private let queue: DispatchQueue
  private var previous: Data?
  private var previousLandscape: Bool?
  private var previousSequence: UInt32?
  private let sequenced: Bool
  private var previousFile: ino_t?
  private static let framebuffer: off_t = 0x9f00_0000 - 0x4000_0000

  init(name: String, width: Int, height: Int, sequenced: Bool = false) {
    self.sequenced = sequenced
    path = dataDirectory.appendingPathComponent("devices/\(name).avd/ram").path
    rgbaPath = dataDirectory.appendingPathComponent("devices/\(name).avd/frame.rgba").path
    self.width = width
    self.height = height
    queue = DispatchQueue(label: "pe.screen.\(name)", qos: .userInteractive)
  }

  func read(completion: @escaping (CGImage?, Bool) -> Void) {
    queue.async { [self] in
      let modern = access(rgbaPath, F_OK) == 0
      let length = width * height * (modern ? 4 : 2)
      var landscape = width > height
      var bytes = Data(count: length)
      let n = bytes.withUnsafeMutableBytes { buf -> Int in
        let fd = open(modern ? rgbaPath : path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW)
        guard fd >= 0 else { return -1 }
        defer { close(fd) }
        if !modern { return pread(fd, buf.baseAddress, length, Self.framebuffer) }
        guard flock(fd, LOCK_SH) == 0 else { return -1 }
        var info = stat()
        guard fstat(fd, &info) == 0 else { return -1 }
        // Legacy, headerless RGBA frames are in the device's configured orientation.
        if info.st_size == length { return pread(fd, buf.baseAddress, length, 0) }
        guard info.st_size == length + 16 else { return -1 }
        var header = [UInt32](repeating: 0, count: 4)
        guard pread(fd, &header, 16, 0) == 16, (1...4096).contains(header[0]),
          (1...4096).contains(header[1]), (1...2).contains(header[2])
        else { return -1 }
        landscape = header[0] > header[1]
        // The fourth word from ADB screencap is a color space, not a sequence.
        // Only the Google shared-memory stream publishes frame numbers.
        if sequenced, header[3] != 0, previousSequence == header[3], previous != nil,
           previousLandscape == landscape, previousFile == info.st_ino { return -2 }
        let count = pread(fd, buf.baseAddress, length, 16)
        previousFile = info.st_ino
        previousSequence = count == length ? header[3] : nil
        return count
      }
      if n == -2 {
        DispatchQueue.main.async { completion(nil, true) }
        return
      }
      guard n == length else {
        previous = nil
        DispatchQueue.main.async { completion(nil, false) }
        return
      }
      if previous == bytes && previousLandscape == landscape {
        DispatchQueue.main.async { completion(nil, true) }
        return
      }
      var scaled = modern ? bytes : Data(count: width * height * 4)
      if !modern {
        bytes.withUnsafeBytes { raw in
          let src = raw.bindMemory(to: UInt16.self)
          scaled.withUnsafeMutableBytes { target in
            let dst = target.bindMemory(to: UInt32.self)
            for i in 0..<src.count {
              let pixel = UInt32(src[i])
              let r = (pixel >> 11) & 31
              let g = (pixel >> 5) & 63
              let b = pixel & 31
              let red = (r << 3) | (r >> 2)
              let green = (g << 2) | (g >> 4)
              let blue = (b << 3) | (b >> 2)
              dst[i] = 0xff00_0000 | red << 16 | green << 8 | blue
            }
          }
        }
      }
      let provider = CGDataProvider(data: scaled as CFData)!
      let mode =
        modern
        ? CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.noneSkipLast.rawValue
        : CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.noneSkipFirst.rawValue
      let swapped = landscape != (width > height)
      let w = swapped ? height : width
      let h = swapped ? width : height
      let picture = CGImage(
        width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: w * 4,
        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: mode),
        provider: provider,
        decode: nil, shouldInterpolate: true, intent: .defaultIntent)
      if picture != nil {
        previous = bytes
        previousLandscape = landscape
      }
      DispatchQueue.main.async { completion(picture, picture != nil) }
    }
  }
}
