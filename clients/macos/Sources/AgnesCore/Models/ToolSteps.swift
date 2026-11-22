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
    var blocks: [Block] = []
    var run: [TranscriptItem] = []

    func flush() {
      if let first = run.first {
        let steps = pairedSteps(run)
        if !steps.isEmpty { blocks.append(.steps(id: "steps-" + first.id, steps: steps)) }
      }
      run = []
    }

    for item in items {
      guard item.kind == .activity, item.role == callRole || item.role == resultRole else {
        flush()
        blocks.append(.item(item))
        continue
      }
      run.append(item)
    }
    flush()
    return blocks
  }

  static func pairedSteps(_ run: [TranscriptItem]) -> [Step] {
    let callIDs = Set(run.compactMap { $0.role == callRole ? toolUseID($0) : nil })
    var steps: [Step] = []
    var stepForID: [String: Int] = [:]
    var waiting: [String: TranscriptItem] = [:]

    func attach(_ result: TranscriptItem, to index: Int) {
      steps[index].result = result.raw
    }

    for item in run {
      let id = toolUseID(item)
      if item.role == callRole {
        steps.append(Step(id: item.id, name: item.text, call: item.raw, result: nil, toolUseID: id))
        if let id {
          stepForID[id] = steps.count - 1
          if let result = waiting.removeValue(forKey: id) { attach(result, to: steps.count - 1) }
        }
        continue
      }
      if let id {
        if let index = stepForID[id] {
          attach(item, to: index)
        } else if callIDs.contains(id) {
          waiting[id] = item
        } else {
          steps.append(Step(id: item.id, name: item.text, call: nil, result: item.raw, toolUseID: id))
        }
        continue
      }
      if let last = steps.indices.last, steps[last].result == nil, steps[last].call != nil, steps[last].toolUseID == nil {
        steps[last].result = item.raw
      } else {
        steps.append(Step(id: item.id, name: item.text, call: nil, result: item.raw))
      }
    }
    for (_, item) in waiting.sorted(by: { $0.key < $1.key }) {
      steps.append(Step(id: item.id, name: item.text, call: nil, result: item.raw, toolUseID: toolUseID(item)))
    }
    return steps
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
