import Cocoa
import Darwin

// Exercise the real reader without booting Android or allocating full guest RAM.
@main
struct FrameReaderTests {
  static func main() throws {
    let scratch = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    setenv("PACKETEMU_HOME", scratch.path, 1)
    precondition(dataDirectory.path == scratch.path)
    let dir = dataDirectory.appendingPathComponent("devices/Fixture.avd")
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    let ram = dir.appendingPathComponent("ram")
    let reader = FrameReader(name: "Fixture", width: 2, height: 1)
    func draw(_ bytes: [UInt8]) {
      if !FileManager.default.fileExists(atPath: ram.path) {
        precondition(FileManager.default.createFile(atPath: ram.path, contents: nil))
      }
      let file = try! FileHandle(forWritingTo: ram)
      try! file.seek(toOffset: 0x5f00_0000)
      try! file.write(contentsOf: Data(bytes))
      try! file.close()
    }
    let redGreen: [UInt8] = [0, 0xf8, 0xe0, 0x07]
    func step(_ i: Int) {
      switch i {
      case 0: break
      case 1: draw([0xff])
      case 2: draw(redGreen)
      case 3: break
      case 4: draw([0x1f, 0, 0xff, 0xff])
      case 5: try! FileManager.default.removeItem(at: ram)
      case 6: draw(redGreen)
      case 7:
        try! Data([255, 0, 0, 255, 0, 255, 0, 255]).write(
          to: dir.appendingPathComponent("frame.rgba"))
      case 8: break
      case 9, 10:
        // An unchanged solid frame can still change orientation.
        let shape: [UInt8] = i == 9 ? [1, 2] : [2, 1]
        try! Data(
          [shape[0], 0, 0, 0, shape[1], 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
            + Array(repeating: 255, count: 8)
        )
        .write(to: dir.appendingPathComponent("frame.rgba"))
      case 11:
        // Same nonzero dataspace, different pixels on the independent backend.
        try! Data([2,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0,0,0,255,255,255,255,0,255])
          .write(to: dir.appendingPathComponent("frame.rgba"))
      default:
        try! FileManager.default.removeItem(at: scratch)
        print(
          "PASS: missing, short, RGB565, unchanged, changed, removed, recreated, RGBA, rotation")
        exit(0)
      }
      reader.read { image, ok in
        switch i {
        case 0, 1, 5: precondition(!ok && image == nil)
        case 3, 8: precondition(ok && image == nil)
        case 11:
          precondition(ok && image?.width == 2 && image?.height == 1)
          precondition(image!.dataProvider!.data! as Data == Data([0,0,255,255,255,255,0,255]))
        case 7:
          precondition(ok && image?.width == 2)
          precondition(
            image!.dataProvider!.data! as Data == Data([255, 0, 0, 255, 0, 255, 0, 255]))
          precondition(image!.bitmapInfo.contains(.byteOrder32Big))
        case 9, 10:
          precondition(ok && image?.width == (i == 9 ? 1 : 2))
          precondition(image?.height == (i == 9 ? 2 : 1))
          precondition(image?.bytesPerRow == (i == 9 ? 4 : 8))
        default:
          precondition(ok && image?.width == 2 && image?.height == 1)
          let data = image!.dataProvider!.data! as Data
          let expected: [UInt8] =
            i == 4
            ? [255, 0, 0, 255, 255, 255, 255, 255] : [0, 0, 255, 255, 0, 255, 0, 255]
          precondition(data == Data(expected))
        }
        step(i + 1)
      }
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + 8) {
      try? FileManager.default.removeItem(at: scratch)
      print("FAIL: pending read never completed")
      exit(1)
    }
    step(0)
    dispatchMain()
  }
}
