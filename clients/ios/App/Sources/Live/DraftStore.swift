import Foundation

@MainActor
final class DraftStore {
  struct Entry: Equatable {
    let text: String
    let unconfirmed: Bool
  }

  private var entries: [String: Entry] = [:]
  private var owners: [String: Int] = [:]

  var hasUnsent: Bool { !entries.isEmpty }

  func open(_ sessionID: String) -> (restored: Entry?, owner: Int) {
    let owner = owners[sessionID, default: 0] + 1
    owners[sessionID] = owner
    return (entries[sessionID], owner)
  }

  func save(_ entry: Entry?, for sessionID: String, owner: Int) {
    guard owners[sessionID] == owner else { return }
    entries[sessionID] = entry
  }

  func clear(_ sessionID: String, ifStill text: String) {
    guard entries[sessionID]?.text == text else { return }
    entries[sessionID] = nil
  }
}
