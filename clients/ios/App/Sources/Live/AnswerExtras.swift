import AgnesCore
import Foundation

struct ClaimRow: Equatable, Identifiable {
  let id: String
  let kind: String
  let ref: String
  let title: String?
  let version: Int?
  let query: String?
  let verified: Bool?
  let origin: String?
  let why: String?

  var isAssumption: Bool { kind == "assumption" }

  var label: String {
    let trimmedTitle = title?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    switch kind {
    case "artifact":
      let name = trimmedTitle.isEmpty ? (ref.isEmpty ? "Untitled artifact" : ref) : trimmedTitle
      let bits = [version.map { "v\($0)" } ?? "", query ?? ""].filter { !$0.isEmpty }
      return ([name] + bits).joined(separator: " · ")
    case "memory", "decision":
      return trimmedTitle.isEmpty ? ref : trimmedTitle
    case "table", "metric":
      guard trimmedTitle.isEmpty else { return trimmedTitle }
      let last = ref.split(whereSeparator: { $0 == "/" || $0 == "." }).last.map(String.init) ?? ref
      return AnswerChartSpec.readableName(last)
    default:
      return ref
    }
  }

  var kindWord: String { ChatText.kindWords[kind] ?? kind }
}

struct MessageFile: Equatable, Identifiable {
  let name: String
  let path: String
  let sizeBytes: Int

  var id: String { path }

  var kind: String {
    guard let dot = name.lastIndex(of: "."), dot != name.startIndex else { return "FILE" }
    let ext = name[name.index(after: dot)...]
    guard (1...5).contains(ext.count), ext.allSatisfy({ $0.isLetter || $0.isNumber }) else { return "FILE" }
    return ext.uppercased()
  }

  var meta: String {
    let word = MessageFile.kindWords[kind]
    let size = sizeBytes > 0 ? ByteCountFormatter.string(fromByteCount: Int64(sizeBytes), countStyle: .file) : ""
    return [word ?? "", size].filter { !$0.isEmpty }.joined(separator: " · ")
  }

  static let kindWords: [String: String] = [
    "DOC": "Word document", "DOCX": "Word document", "MD": "Text document", "TXT": "Text file", "PDF": "PDF",
    "PPT": "PowerPoint", "PPTX": "PowerPoint", "XLS": "Spreadsheet", "XLSX": "Spreadsheet", "CSV": "CSV table",
    "PNG": "Image", "JPG": "Image", "SVG": "Image", "HTML": "Web page",
  ]

  static let helperScript = try? NSRegularExpression(
    pattern: "\\.(py|sh|bash|js|mjs|ts|rb|pl|ps1|bat)$", options: [.caseInsensitive])

  var isHelperScript: Bool {
    let value = name.isEmpty ? path : name
    return Self.helperScript?.firstMatch(in: value, range: NSRange(value.startIndex..., in: value)) != nil
  }
}

struct ArtifactResult: Equatable, Identifiable {
  let id: String
  let version: Int
  let title: String
  let created: Bool
  let visibility: String?
  let audience: String?

  var meta: String {
    var audienceLabel = ""
    if visibility == "public" {
      audienceLabel = "Public link"
    } else if created, audience != "everyone" {
      audienceLabel = "Private"
    }
    return [created ? ChatText.newArtifact : ChatText.version(version), audienceLabel]
      .filter { !$0.isEmpty }.joined(separator: " · ")
  }
}

struct ConversationArtifactRow: Equatable, Identifiable {
  let id: String
  let title: String
  let version: Int?
}

enum AnswerExtras {
  static let servers = ["mcp__agnes__", "mcp__agnes-foundation__", "mcp__host__"]
  static let resultTools: Set<String> = ["artifact_create", "artifact_update"]
  static let readerPath = try? NSRegularExpression(pattern: "^https?://[^/]+/p/[A-Za-z0-9_-]+/?$")
  static let blank = try? NSRegularExpression(pattern: "\\{\\{([^{}]+)\\}\\}")

  static func claims(_ sources: JSONValue?) -> [ClaimRow] {
    (sources?["claims"]?.arrayValue ?? []).enumerated().compactMap { index, claim in
      guard let kind = claim["kind"]?.stringValue, let ref = claim["ref"]?.stringValue else { return nil }
      return ClaimRow(
        id: "\(index)-\(kind)-\(ref)", kind: kind, ref: ref, title: claim["title"]?.stringValue,
        version: claim["version"]?.intValue, query: claim["query"]?.stringValue,
        verified: claim["verified"]?.boolValue, origin: claim["origin"]?.stringValue,
        why: claim["why"]?.stringValue)
    }
  }

  static func files(_ value: JSONValue?) -> [MessageFile] {
    let all: [MessageFile] = (value?.arrayValue ?? []).compactMap { entry in
      guard let path = entry["path"]?.stringValue, !path.isEmpty else { return nil }
      let name = entry["name"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 }
        ?? path.split(separator: "/").last.map(String.init) ?? path
      return MessageFile(name: name, path: path, sizeBytes: entry["size_bytes"]?.intValue ?? 0)
    }
    let kept = all.filter { !$0.isHelperScript }
    return kept.isEmpty ? all : kept
  }

  static func conversationArtifacts(_ value: JSONValue?) -> [ConversationArtifactRow]? {
    guard let list = value?.arrayValue else { return nil }
    return list.compactMap { entry in
      guard let id = entry["artifact_id"]?.stringValue, !id.isEmpty else { return nil }
      let title = entry["title"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 } ?? PhoneText.untitled
      let version = entry["new_version"]?.intValue ?? entry["version"]?.intValue ?? entry["head_version"]?.intValue
      return ConversationArtifactRow(id: id, title: title, version: version)
    }
  }

  static func unwrapped(_ result: JSONValue) -> JSONValue {
    let first = unwrapOnce(result)
    if case .string = result, first != result, envelopeText(first) != nil { return unwrapOnce(first) }
    return first
  }

  static func envelopeText(_ value: JSONValue) -> String? {
    guard let content = value["content"]?.arrayValue else { return nil }
    let texts = content.compactMap { item -> String? in
      guard item["type"]?.stringValue == "text" else { return nil }
      return item["text"]?.stringValue
    }
    return texts.isEmpty ? nil : texts.joined(separator: "\n")
  }

  static func unwrapOnce(_ result: JSONValue) -> JSONValue {
    guard let text = result.stringValue ?? envelopeText(result) else { return result }
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.hasPrefix("{") || trimmed.hasPrefix("["), let data = trimmed.data(using: .utf8),
      let parsed = try? JSONDecoder().decode(JSONValue.self, from: data)
    else { return .string(text) }
    return parsed
  }

  static func artifactResult(tool: String, args: JSONValue?, result: JSONValue?) -> ArtifactResult? {
    guard let result, !result.isNull, servers.contains(where: tool.hasPrefix) else { return nil }
    let bare = tool.components(separatedBy: "__").last ?? tool
    guard resultTools.contains(bare), let output = unwrapped(result).objectValue else { return nil }
    guard let raw = output["url"]?.stringValue, !raw.isEmpty, let readerPath,
      readerPath.firstMatch(in: raw, range: NSRange(raw.startIndex..., in: raw)) != nil
    else { return nil }
    let created = bare == "artifact_create"
    guard let id = (created ? output["id"] : output["artifact_id"])?.stringValue, !id.isEmpty,
      let version = (created ? output["head_version"] : output["number"])?.intValue, version >= 1
    else { return nil }
    let title = output["title"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 }
      ?? args?["title"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 } ?? "Untitled artifact"
    return ArtifactResult(
      id: id, version: version, title: title, created: created, visibility: output["visibility"]?.stringValue,
      audience: output["instance_audience"]?.stringValue)
  }

  static func resolvedBlanks(_ raw: String) -> String? {
    guard let blank else { return nil }
    let matches = blank.matches(in: raw, range: NSRange(raw.startIndex..., in: raw))
    var out = ""
    var cursor = raw.startIndex
    var found = false
    for match in matches {
      guard let whole = Range(match.range, in: raw), let hintRange = Range(match.range(at: 1), in: raw) else { continue }
      let hint = raw[hintRange].trimmingCharacters(in: .whitespaces)
      guard !hint.isEmpty else { continue }
      out += raw[cursor..<whole.lowerBound] + hint
      cursor = whole.upperBound
      found = true
    }
    return found ? out + raw[cursor...] : nil
  }
}
