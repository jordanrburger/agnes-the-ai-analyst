import Foundation

public enum ToolSteps {
  public static let callRole = "tool_call"
  public static let resultRole = "tool_result"

  public struct Step: Identifiable, Equatable {
    public let id: String
    public let name: String
    public let call: JSONValue?
    public var result: JSONValue?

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
      if pendingID == nil { pendingID = "steps-" + item.id }
      if item.role == resultRole, let last = pending.indices.last, pending[last].result == nil {
        pending[last].result = item.raw
      } else if item.role == resultRole {
        pending.append(Step(id: item.id, name: item.text, call: nil, result: item.raw))
      } else {
        pending.append(Step(id: item.id, name: item.text, call: item.raw, result: nil))
      }
    }
    flush()
    return blocks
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
