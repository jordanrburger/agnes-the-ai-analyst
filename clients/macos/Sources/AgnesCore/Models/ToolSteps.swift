import Foundation

public enum ToolSteps {
  public static let callRole = "tool_call"
  public static let resultRole = "tool_result"
  public static let toolUseTagPrefix = "tool_use_id:"

  public static func toolUseTag(_ id: String) -> String { toolUseTagPrefix + id }

  static func toolUseID(_ item: TranscriptItem) -> String? {
    item.tags.first { $0.hasPrefix(toolUseTagPrefix) }.map { String($0.dropFirst(toolUseTagPrefix.count)) }
  }

  public struct Step: Identifiable, Equatable {
    public let id: String
    public let name: String
    public let call: JSONValue?
    public var result: JSONValue?
    public var toolUseID: String? = nil

    public var title: String { ToolSteps.humanize(name) }
  }

  public enum Block: Identifiable, Equatable {
    case item(TranscriptItem)
    case steps(id: String, steps: [Step])

    public var id: String {
      switch self {
      case .item(let item): item.id
      case .steps(let id, _): id
      }
    }
  }

  public static func blocks(from items: [TranscriptItem]) -> [Block] {
    let paired = pairByID(items)
    var blocks: [Block] = []
    var pending: [Step] = []
    var pendingID: String?

    func flush() {
      if let pendingID, !pending.isEmpty {
        blocks.append(.steps(id: pendingID, steps: pending))
      }
      pending = []
      pendingID = nil
    }

    for item in items {
      guard item.kind == .activity, item.role == callRole || item.role == resultRole else {
        flush()
        blocks.append(.item(item))
        continue
      }
      if item.role == resultRole, paired.consumed.contains(item.id) { continue }
      if pendingID == nil { pendingID = "steps-" + item.id }
      let id = toolUseID(item)
      if item.role == callRole {
        pending.append(
          Step(id: item.id, name: item.text, call: item.raw, result: paired.results[item.id] ?? nil, toolUseID: id))
      } else if id == nil, let last = pending.indices.last, pending[last].result == nil,
        pending[last].toolUseID == nil
      {
        pending[last].result = item.raw
      } else {
        pending.append(Step(id: item.id, name: item.text, call: nil, result: item.raw, toolUseID: id))
      }
    }
    flush()
    return blocks
  }

  static func pairByID(_ items: [TranscriptItem]) -> (results: [String: JSONValue?], consumed: Set<String>) {
    var results: [String: JSONValue?] = [:]
    var consumed: Set<String> = []
    var turn: [TranscriptItem] = []

    func settle() {
      var callForID: [String: String] = [:]
      for item in turn where item.role == callRole {
        if let id = toolUseID(item), callForID[id] == nil { callForID[id] = item.id }
      }
      for item in turn where item.role == resultRole {
        guard let id = toolUseID(item), let call = callForID[id] else { continue }
        results[call] = .some(item.raw)
        consumed.insert(item.id)
      }
      turn = []
    }

    for item in items {
      if item.kind == .user {
        settle()
        continue
      }
      if item.kind == .activity, item.role == callRole || item.role == resultRole { turn.append(item) }
    }
    settle()
    return (results, consumed)
  }

  public static func awaitsOutput(_ items: [TranscriptItem], turnActive: Bool) -> Bool {
    guard turnActive, let last = items.last else { return false }
    switch last.kind {
    case .user:
      return true
    case .agent:
      return last.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    case .activity:
      return last.role != callRole && last.role != resultRole
    case .note, .card:
      return false
    }
  }

  private static let mcpPrefix = try? NSRegularExpression(pattern: "^mcp__.+?__(.+)$")

  public static func humanize(_ name: String) -> String {
    var plain = name
    if let mcpPrefix,
      let match = mcpPrefix.firstMatch(in: name, range: NSRange(name.startIndex..., in: name)),
      let range = Range(match.range(at: 1), in: name)
    {
      plain = String(name[range])
    }
    let words = plain.replacingOccurrences(of: "_", with: " ")
      .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    guard let first = words.first else { return name }
    return first.uppercased() + words.dropFirst()
  }
}
