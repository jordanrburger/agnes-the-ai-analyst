import Darwin
import Foundation

struct PrivateTemporaryFile: Sendable {
  let url: URL

  init(contents: Data, suffix: String, directory: URL = FileManager.default.temporaryDirectory)
    throws
  {
    let url = directory.appendingPathComponent("agnes-" + UUID().uuidString + suffix)
    let descriptor = Darwin.open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
    guard descriptor >= 0 else {
      throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: url.path])
    }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    do {
      try handle.write(contentsOf: contents)
      try handle.close()
    } catch {
      try? handle.close()
      unlink(url.path)
      throw error
    }
    self.url = url
  }

  func remove() {
    unlink(url.path)
  }
}
