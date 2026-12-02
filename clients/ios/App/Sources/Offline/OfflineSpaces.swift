import Foundation

struct OfflineSpaceIndex: Codable, Equatable, Sendable {
  let title: String
  let groups: [SpaceIndexGroup]
  let more: Bool

  var items: [SpaceIndexItem] { groups.flatMap(\.items) }
  func without(_ id: String) -> OfflineSpaceIndex {
    OfflineSpaceIndex(
      title: title,
      groups: groups.map { SpaceIndexGroup(label: $0.label, items: $0.items.filter { $0.id != id }) }
        .filter { !$0.items.isEmpty }, more: more)
  }

  var members: [SpaceIndexItem] { items.filter { !$0.locked } }
  var locked: [SpaceIndexItem] { items.filter(\.locked) }
}

struct OfflineSpace: Equatable, Sendable {
  let homeIsIndex: Bool
  let index: OfflineSpaceIndex
}

struct OfflineIsSpace: Error {}

enum OfflineMember: Equatable, Sendable {
  case waiting
  case saving
  case saved
  case refused(OfflineRefusal)
}

enum OfflineSpaceQuestion: Hashable, Sendable {
  case metered
  case size(Int)

  var isSize: Bool { self != .metered }
}

struct OfflineSpaceSave: Equatable, Sendable {
  enum Phase: Equatable, Sendable {
    case running
    case asking(OfflineSpaceQuestion)
    case stopped(OfflineRefusal?)
    case finished
  }

  static let members = 100
  static let budget = 500 * 1024 * 1024
  static let estimateAfter = 3

  var index: OfflineSpaceIndex?
  var states: [String: OfflineMember] = [:]
  var phase: Phase = .running
  var savesList = false
  var discovers = false
  var acceptsMetered = false
  var acceptsSize = false

  var total: Int { index?.members.count ?? 0 }
  var saved: Int { states.values.filter { $0 == .saved }.count }
  var isRunning: Bool { phase == .running }

  var excluded: [(item: SpaceIndexItem, reason: OfflineRefusal?)] {
    guard let index else { return [] }
    let refused = index.members.compactMap { item -> (item: SpaceIndexItem, reason: OfflineRefusal?)? in
      switch states[item.id] {
      case .saved, .saving: nil
      case .refused(let reason): (item, reason)
      case .waiting, nil: isRunning ? nil : (item, nil)
      }
    }
    return refused + index.locked.map { ($0, .denied) }
  }

  func question(sizes: [Int], list: Int, metered: Bool) -> OfflineSpaceQuestion? {
    if metered, !acceptsMetered { return .metered }
    let bytes = list + sizes.reduce(0, +)
    let expected = sizes.count >= Self.estimateAfter ? list + sizes.reduce(0, +) / sizes.count * total : bytes
    return max(bytes, expected) > Self.budget && !acceptsSize ? .size(max(bytes, expected)) : nil
  }

  static func ends(_ refusal: OfflineRefusal) -> Bool {
    switch refusal {
    case .offline, .busy, .noSpace, .noPasscode, .turnedOff, .notOffered, .storage, .protection: true
    default: false
    }
  }

  static func settles(_ refusal: OfflineRefusal) -> Bool {
    switch refusal {
    case .password, .liveData, .sheet, .space, .trashed, .expired, .noVersion, .unknownServer, .credential, .tooLarge,
      .denied:
      true
    default: false
    }
  }
}

extension SpaceIndexItem {
  var stored: SpaceIndexItem {
    guard locked else { return self }
    return SpaceIndexItem(
      id: id, title: title, summary: nil, coverURL: nil, updatedAt: nil, locked: true, requestAccessURL: nil)
  }
}

extension OfflineManifest {
  func shows(pageID: String?) -> Bool { document(pageID: pageID) != nil || (pageID == nil && index != nil) }

  func settledMembers(in next: OfflineSpaceIndex) -> [String: OfflineRefusal]? {
    let known = Dictionary(index?.items.map { ($0.id, $0) } ?? [], uniquingKeysWith: { first, _ in first })
    let kept = next.items.filter { known[$0.id] == $0 }.map(\.id)
    return settledMembers?.filter { kept.contains($0.key) }
  }

  mutating func settle(_ states: [String: OfflineMember], asked: OfflineSpaceIndex) -> Bool {
    guard let index else { return false }
    let before = settledMembers ?? [:]
    var settled = before
    let rows = Dictionary(asked.items.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
    let listed = Dictionary(index.items.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
    for (id, state) in states {
      settled[id] = nil
      guard let row = rows[id], row == listed[id] else { continue }
      if case .refused(let refusal) = state, OfflineSpaceSave.settles(refusal) { settled[id] = refusal }
    }
    settledMembers = settled
    return settled != before
  }

  func opensList(_ ref: String?, version: Int?) -> Bool {
    index != nil && version == nil && (ref == nil || ref == Self.home || ref == homeID)
  }

  func refusal(_ facts: OfflineFacts, now: Date) -> OfflineRefusal? {
    let refusal = facts.refusal(now: now)
    return index != nil && refusal == .noVersion ? nil : refusal
  }
}
