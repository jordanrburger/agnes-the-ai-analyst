import Foundation

public struct SourceClaim: Equatable, Sendable {
  public let kind: String
  public let ref: String
  public let origin: String?
  public let why: String?

  public var isAssumption: Bool { kind == "assumption" }
}

public struct SourcesBlock: Equatable, Sendable {
  public let claims: [SourceClaim]

  public var provenance: [SourceClaim] { claims.filter { !$0.isAssumption } }
  public var assumptions: [SourceClaim] { claims.filter(\.isAssumption) }
  public var judgedCount: Int { assumptions.filter { $0.origin == "judgment" }.count }
}

public enum SourcesTrailer {
  public struct Result: Equatable {
    public let text: String
    public let block: SourcesBlock?
  }

  public static let kinds: Set<String> = [
    "table", "metric", "glossary", "document", "artifact", "memory", "decision", "assumption",
  ]

  public static let origins = ["user", "definition", "data", "judgment"]

  private static let originAliases: [String: String] = [
    "user": "user", "question": "user", "asked": "user", "request": "user",
    "definition": "definition", "defined": "definition", "model": "definition",
    "semantic": "definition", "semantic model": "definition", "metric": "definition",
    "glossary": "definition", "knowledge": "definition", "knowledge base": "definition",
    "docs": "definition", "documentation": "definition",
    "data": "data", "schema": "data", "missing": "data", "missing data": "data", "proxy": "data",
    "judgment": "judgment", "judgement": "judgment", "own": "judgment", "my own": "judgment",
    "analyst": "judgment", "default": "judgment", "choice": "judgment", "guess": "judgment",
    "inference": "judgment",
  ]

  private static let segmentKeys: [String: String] = [
    "origin": "origin", "from": "origin", "source": "origin",
    "why": "why", "because": "why", "reason": "why", "rationale": "why",
  ]

  private static let opener = try? NSRegularExpression(
    pattern: "```sources[ \\t]*\\r?\\n", options: [.caseInsensitive])
  private static let closer = "```"

  public static func parse(_ text: String) -> Result {
    guard let opener else { return Result(text: text, block: nil) }
    var output = text
    var firstBody: String?
    while let match = opener.firstMatch(
      in: output, range: NSRange(output.startIndex..., in: output)),
      let openRange = Range(match.range, in: output),
      let closeRange = output.range(of: closer, range: openRange.upperBound..<output.endIndex)
    {
      if firstBody == nil { firstBody = String(output[openRange.upperBound..<closeRange.lowerBound]) }
      output.removeSubrange(openRange.lowerBound..<closeRange.upperBound)
    }
    guard let firstBody else { return Result(text: text, block: nil) }
    let trimmed = output.replacingOccurrences(
      of: "\\s+$", with: "", options: .regularExpression)
    return Result(text: trimmed, block: SourcesBlock(claims: claims(in: firstBody)))
  }

  public static func claims(in body: String) -> [SourceClaim] {
    body.split(separator: "\n").compactMap { line in
      let trimmed = line.trimmingCharacters(in: .whitespaces)
      guard let colon = trimmed.firstIndex(of: ":") else { return nil }
      let kind = trimmed[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
      let ref = trimmed[trimmed.index(after: colon)...].trimmingCharacters(in: .whitespaces)
      guard kinds.contains(kind), !ref.isEmpty else { return nil }
      guard kind == "assumption" else {
        return SourceClaim(kind: kind, ref: ref, origin: nil, why: nil)
      }
      let split = splitAssumption(ref)
      return SourceClaim(kind: kind, ref: split.statement, origin: split.origin, why: split.why)
    }
  }

  public static func splitAssumption(_ ref: String) -> (statement: String, origin: String?, why: String?) {
    let parts = ref.components(separatedBy: "|")
    var buckets: [String: [String]] = ["statement": [parts[0]], "origin": [], "why": []]
    var current = "statement"
    for segment in parts.dropFirst() {
      if let colon = segment.firstIndex(of: ":"),
        let key = segmentKeys[segment[..<colon].trimmingCharacters(in: .whitespaces).lowercased()]
      {
        current = key
        buckets[key] = [String(segment[segment.index(after: colon)...])]
      } else {
        buckets[current, default: []].append(segment)
      }
    }
    let statement = (buckets["statement"] ?? []).joined(separator: "|")
      .trimmingCharacters(in: .whitespaces)
    let origin = buckets["origin"].flatMap { $0.isEmpty ? nil : normalizeOrigin($0.joined(separator: "|")) }
    let why = (buckets["why"] ?? []).joined(separator: "|")
      .trimmingCharacters(in: .whitespaces)
      .trimmingCharacters(in: CharacterSet(charactersIn: "`"))
      .trimmingCharacters(in: .whitespaces)
    return (statement, origin, why.isEmpty ? nil : why)
  }

  public static func normalizeOrigin(_ raw: String) -> String? {
    let key = raw.trimmingCharacters(in: .whitespaces)
      .trimmingCharacters(in: CharacterSet(charactersIn: "`'\""))
      .lowercased()
      .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    return originAliases[key]
  }
}
