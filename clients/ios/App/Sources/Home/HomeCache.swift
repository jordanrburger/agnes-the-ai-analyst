import CryptoKit
import Foundation

struct HomeSnapshot: Codable, Equatable, Sendable {
  var numbers: WatchedNumbers?
  var numbersAt: Date?
  var meetings: DayFeed?
  var meetingsAt: Date?
  var tasks: DayFeed?
  var tasksAt: Date?
}

final class HomeCache: @unchecked Sendable {
  private let root: URL
  private let lock = NSLock()

  init(root: URL? = nil) {
    self.root =
      root
      ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("home-cache", isDirectory: true)
  }

  static func digest(_ value: String) -> String {
    SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
  }

  private func folder(_ origin: String) -> URL {
    root.appendingPathComponent(Self.digest(origin), isDirectory: true)
  }

  private func file(_ account: Account) -> URL {
    folder(account.origin).appendingPathComponent(Self.digest(account.credential) + ".json")
  }

  func load(_ account: Account) -> HomeSnapshot? {
    lock.withLock {
      guard let data = try? Data(contentsOf: file(account)) else { return nil }
      return try? JSONDecoder().decode(HomeSnapshot.self, from: data)
    }
  }

  func save(_ snapshot: HomeSnapshot, for account: Account) {
    lock.withLock {
      guard let data = try? JSONEncoder().encode(snapshot) else { return }
      let target = file(account)
      do {
        try FileManager.default.createDirectory(
          at: target.deletingLastPathComponent(), withIntermediateDirectories: true,
          attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        var base = root
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? base.setResourceValues(values)
        try data.write(to: target, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
      } catch {
        return
      }
    }
  }

  func sweep(keeping accounts: [Account]) {
    lock.withLock {
      var kept: [String: Set<String>] = [:]
      for account in accounts {
        kept[Self.digest(account.origin), default: []].insert(Self.digest(account.credential) + ".json")
      }
      let folders = (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? []
      for folder in folders {
        guard let files = kept[folder.lastPathComponent] else {
          try? FileManager.default.removeItem(at: folder)
          continue
        }
        let entries = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        for entry in entries where !files.contains(entry.lastPathComponent) {
          try? FileManager.default.removeItem(at: entry)
        }
      }
    }
  }
}
