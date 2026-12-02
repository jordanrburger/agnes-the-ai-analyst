import Foundation

public enum AnswerText {
  public static let heldFences: [String] = [
    "mermaid", "flint", "flint-chart", "svg", "sources", "next_actions", "run_report", "builder_patch",
    "agnes-view",
  ]

  public static func prepared(_ text: String, streaming: Bool, rawSvg: Bool = true) -> String {
    let stripped = IconTokens.repair(TrailerFences.strip(text))
    let answer = rawSvg ? SvgFence.fenceRawSvg(stripped) : stripped
    return streaming ? StreamingTail.withholdOpenTail(answer, held: heldFences, tableHead: true) : answer
  }
}

public enum TrailerFences {
  static let names = ["sources", "next_actions", "run_report", "setup_choices", "settings_change", "builder_patch"]

  static let openers: [NSRegularExpression] = names.compactMap {
    try? NSRegularExpression(pattern: "```\($0)[ \\t]*\\r?\\n", options: [.caseInsensitive])
  }

  public static func strip(_ markdown: String) -> String {
    var out = markdown
    for opener in openers {
      while let match = opener.firstMatch(in: out, range: NSRange(out.startIndex..., in: out)),
        let open = Range(match.range, in: out)
      {
        guard let close = out.range(of: "```", range: open.upperBound..<out.endIndex) else { break }
        out.removeSubrange(open.lowerBound..<close.upperBound)
      }
    }
    while let last = out.unicodeScalars.last, CharacterSet.whitespacesAndNewlines.contains(last) {
      out.unicodeScalars.removeLast()
    }
    return out
  }
}

public enum StreamingTail {
  static let tableRow = try? NSRegularExpression(pattern: "^ {0,3}\\|")
  static let tableDelimiterPartial = try? NSRegularExpression(pattern: "^ {0,3}\\|?[ :|-]*$")
  static let tableHeadFirstCellMax = 80

  public static func withholdOpenTail(_ text: String, held: [String], tableHead: Bool) -> String {
    let visible: String
    if let fence = openFence(text) {
      guard fence.language == nil || held.contains(fence.language ?? "") else { return text }
      visible = String(text[..<fence.start])
    } else {
      visible = text
    }
    return tableHead ? withholdTableHead(visible) : visible
  }

  static func openFence(_ text: String) -> (start: String.Index, language: String?)? {
    var open: (start: String.Index, marker: [UInt8], language: String?)?
    var position = text.startIndex
    while true {
      let newline = text[position...].firstIndex(of: "\n")
      let lineEnd = newline ?? text.endIndex
      let line = Array(text[position..<lineEnd].utf8)
      if let current = open {
        if newline != nil, Scan.closesFence(line, marker: current.marker) { open = nil }
      } else if let marker = Scan.fenceMarker(line), let end = Scan.fenceLineEnd(line) {
        let info = String(decoding: line[end...], as: UTF8.self)
          .trimmingCharacters(in: .whitespaces)
          .split(whereSeparator: \.isWhitespace).first.map(String.init) ?? ""
        open = (position, marker, newline == nil ? nil : info.lowercased())
      }
      guard let newline else { break }
      position = text.index(after: newline)
    }
    return open.map { ($0.start, $0.language) }
  }

  static func matches(_ regex: NSRegularExpression?, _ value: Substring) -> Bool {
    let string = String(value)
    return regex?.firstMatch(in: string, range: NSRange(string.startIndex..., in: string)) != nil
  }

  static func withholdTableHead(_ text: String) -> String {
    let lastNewline = text.lastIndex(of: "\n")
    let last = lastNewline.map { text[text.index(after: $0)...] } ?? text[...]
    let previousNewline = lastNewline.flatMap { text[..<$0].lastIndex(of: "\n") }
    let previous: Substring? = lastNewline.map { newline in
      previousNewline.map { text[text.index(after: $0)..<newline] } ?? text[..<newline]
    }
    let previousIsRow = previous.map { matches(tableRow, $0) } ?? false

    if matches(tableRow, last), !previousIsRow {
      let pipes = last.filter { $0 == "|" }.count
      let isProse = pipes < 2 && last.count > tableHeadFirstCellMax
      if isProse { return text }
      return lastNewline.map { String(text[...$0]) } ?? ""
    }

    if previousIsRow, matches(tableDelimiterPartial, last) {
      let secondNewline = previousNewline.flatMap { text[..<$0].lastIndex(of: "\n") }
      let earlier: Substring? = previousNewline.map { newline in
        secondNewline.map { text[text.index(after: $0)..<newline] } ?? text[..<newline]
      }
      if let earlier, matches(tableRow, earlier) { return text }
      return previousNewline.map { String(text[...$0]) } ?? ""
    }
    return text
  }
}

public enum IconTokens {
  static let marker = "`icon:"
  static let unclosed = try? NSRegularExpression(
    pattern: "^`icon:([a-z][a-z0-9-]*)(\\*\\*|__)?([ \\t]*)(?=[^`a-z0-9-])")

  public static func repair(_ markdown: String) -> String {
    guard markdown.contains(marker) else { return markdown }
    var openFence: [UInt8]?
    return markdown.split(separator: "\n", omittingEmptySubsequences: false).map { substring -> String in
      let line = String(substring)
      let bytes = Array(line.utf8)
      if let current = openFence {
        if Scan.closesFence(bytes, marker: current) { openFence = nil }
        return line
      }
      if let fence = Scan.fenceMarker(bytes) {
        openFence = fence
        return line
      }
      return line.contains(marker) ? repairLine(line) : line
    }
    .joined(separator: "\n")
  }

  static func repairLine(_ source: String) -> String {
    let line = Array(source)
    var out = ""
    var at = 0
    func runLength(_ from: Int) -> Int {
      var end = from
      while end < line.count, line[end] == "`" { end += 1 }
      return end - from
    }
    func closingRun(_ from: Int, _ size: Int) -> Int {
      var index = from
      while index < line.count {
        if line[index] == "`" {
          let length = runLength(index)
          if length == size { return index }
          index += length
        } else {
          index += 1
        }
      }
      return -1
    }
    while at < line.count {
      guard let tick = line[at...].firstIndex(of: "`") else {
        out += String(line[at...])
        break
      }
      out += String(line[at..<tick])
      let size = runLength(tick)
      let close = closingRun(tick + size, size)
      if close != -1 {
        out += String(line[tick..<(close + size)])
        at = close + size
        continue
      }
      if size == 1, let repaired = repairedOpening(String(line[tick...])) {
        out += repaired.text
        at = tick + repaired.length
        continue
      }
      out += String(line[tick..<(tick + size)])
      at = tick + size
    }
    return out
  }

  static func repairedOpening(_ rest: String) -> (text: String, length: Int)? {
    guard let unclosed,
      let match = unclosed.firstMatch(in: rest, range: NSRange(rest.startIndex..., in: rest)),
      let whole = Range(match.range, in: rest),
      let nameRange = Range(match.range(at: 1), in: rest)
    else { return nil }
    let name = String(rest[nameRange])
    let strong = Range(match.range(at: 2), in: rest).map { String(rest[$0]) } ?? ""
    let space = Range(match.range(at: 3), in: rest).map { String(rest[$0]) } ?? ""
    let token = "`icon:\(name)`"
    let length = rest[whole].count
    let after = String(rest[whole.upperBound...])
    if !strong.isEmpty, after.contains(strong) { return ("\(token) \(strong)", length) }
    return (!strong.isEmpty || !space.isEmpty ? "\(token) " : token, length)
  }
}
