import AgnesCore
import CryptoKit
import Foundation
import ImageIO

actor CoverStore {
  static let shared = CoverStore()

  static let memoryLimit = 240
  static let diskLimitBytes = 256 * 1024 * 1024
  static let maxPixelSize = 960

  private var memory: [String: CGImage] = [:]
  private var order: [String] = []
  private var running: [String: Task<CGImage?, Error>] = [:]
  private var trimmed = false
  private let directory: URL?

  init(directory: URL? = CoverStore.defaultDirectory()) {
    self.directory = directory
  }

  static func defaultDirectory() -> URL? {
    guard let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first else { return nil }
    let bundle = Bundle.main.bundleIdentifier ?? "AgnesDesktop"
    return caches.appendingPathComponent(bundle, isDirectory: true)
      .appendingPathComponent("covers", isDirectory: true)
  }

  static func key(account: AgnesAccount, path: String) -> String {
    let digest = SHA256.hash(data: Data((account.origin.canonical + "|" + account.profile + "|" + path).utf8))
    return digest.map { String(format: "%02x", $0) }.joined()
  }

  func image(path: String, client: AgnesRESTClient) async throws -> CGImage? {
    let key = Self.key(account: client.account, path: path)
    if let hit = memory[key] {
      touch(key)
      return hit
    }
    if let task = running[key] { return try await task.value }
    let file = directory?.appendingPathComponent(key, isDirectory: false)
    let task = Task.detached(priority: .utility) { () throws -> CGImage? in
      if let file, let cached = try? Data(contentsOf: file), let image = Self.decode(cached) {
        return image
      }
      let data = try await client.coverData(path: path)
      guard let image = Self.decode(data) else { return nil }
      if let file { Self.write(data, to: file) }
      return image
    }
    running[key] = task
    defer { running[key] = nil }
    let image = try await task.value
    if let image { remember(image, for: key) }
    trimDiskOnce()
    return image
  }

  private func remember(_ image: CGImage, for key: String) {
    memory[key] = image
    touch(key)
    while order.count > Self.memoryLimit {
      memory[order.removeFirst()] = nil
    }
  }

  private func touch(_ key: String) {
    order.removeAll { $0 == key }
    order.append(key)
  }

  private func trimDiskOnce() {
    guard !trimmed, let directory else { return }
    trimmed = true
    let keys: [URLResourceKey] = [.fileSizeKey, .contentModificationDateKey]
    guard
      let files = try? FileManager.default.contentsOfDirectory(
        at: directory, includingPropertiesForKeys: keys, options: [.skipsHiddenFiles])
    else { return }
    var entries = files.compactMap { file -> (URL, Int, Date)? in
      guard let values = try? file.resourceValues(forKeys: Set(keys)) else { return nil }
      return (file, values.fileSize ?? 0, values.contentModificationDate ?? .distantPast)
    }
    var total = entries.reduce(0) { $0 + $1.1 }
    guard total > Self.diskLimitBytes else { return }
    entries.sort { $0.2 < $1.2 }
    for entry in entries where total > Self.diskLimitBytes {
      try? FileManager.default.removeItem(at: entry.0)
      total -= entry.1
    }
  }

  private static func write(_ data: Data, to file: URL) {
    try? FileManager.default.createDirectory(
      at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
    try? data.write(to: file, options: [.atomic])
  }

  static func decode(_ data: Data) -> CGImage? {
    guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
    let options: [CFString: Any] = [
      kCGImageSourceCreateThumbnailFromImageAlways: true,
      kCGImageSourceCreateThumbnailWithTransform: true,
      kCGImageSourceShouldCacheImmediately: true,
      kCGImageSourceThumbnailMaxPixelSize: maxPixelSize,
    ]
    return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
  }
}
