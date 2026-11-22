import Foundation

public enum SvgFence {
  public static let languages: Set<String> = ["svg", "xml", "html"]

  public static func document(language: String?, body: String) -> String? {
    guard let language, languages.contains(language.lowercased()) else { return nil }
    let text = Array(body.trimmingCharacters(in: .whitespacesAndNewlines).utf8)
    var at = 0
    while true {
      at = Scan.skipWhitespace(text, at)
      guard let skipped = Scan.skipMarkup(text, at) else { break }
      if skipped < 0 { return nil }
      at = skipped
    }
    guard Scan.isSvgRoot(text, at) else { return nil }
    guard Scan.svgEndTagEnd(text, from: at) == text.count else { return nil }
    return String(decoding: text[at...], as: UTF8.self)
  }

  public static func fenceRawSvg(_ markdown: String) -> String {
    let source = Array(markdown.utf8)
    var out: [UInt8] = []
    out.reserveCapacity(source.count + 16)
    var pos = 0
    var openFence: [UInt8]?
    var blockStart = true
    while pos < source.count {
      let line = Scan.lineAt(source, pos)
      let lineBytes = Array(source[line])
      if let marker = openFence {
        if Scan.closesFence(lineBytes, marker: marker) { openFence = nil }
      } else if let fence = Scan.fenceMarker(lineBytes) {
        openFence = fence
      } else if blockStart, Scan.startsWithTag(lineBytes) {
        let end = standaloneSvgEnd(source, start: pos)
        if end >= 0 {
          let body = String(decoding: source[pos..<end], as: UTF8.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
          out.append(contentsOf: Array(asSvgFence(body).utf8))
          pos = end
          blockStart = false
          continue
        }
      }
      blockStart = openFence == nil && Scan.isBlank(lineBytes)
      let next = min(source.count, line.upperBound + 1)
      out.append(contentsOf: source[pos..<next])
      pos = line.upperBound + 1
    }
    return String(decoding: out, as: UTF8.self)
  }

  private static func standaloneSvgEnd(_ text: [UInt8], start: Int) -> Int {
    let root = svgRootAt(text, from: start)
    guard root >= 0 else { return -1 }
    let end = Scan.svgEndTagEnd(text, from: root)
    return end >= 0 && endsBlock(text, at: end) ? end : -1
  }

  private static func svgRootAt(_ text: [UInt8], from: Int) -> Int {
    var at = from
    while true {
      at = Scan.skipWhitespace(text, at)
      guard let skipped = Scan.skipMarkup(text, at) else {
        return Scan.isSvgRoot(text, at) ? at : -1
      }
      if skipped < 0 { return -1 }
      at = skipped
    }
  }

  private static func endsBlock(_ text: [UInt8], at: Int) -> Bool {
    let line = Scan.lineAt(text, at)
    guard Scan.isBlank(Array(text[line])) else { return false }
    guard line.upperBound < text.count else { return true }
    return Scan.isBlank(Array(text[Scan.lineAt(text, line.upperBound + 1)]))
  }

  private static func asSvgFence(_ body: String) -> String {
    var longest = 0
    var run = 0
    for character in body.utf8 {
      if character == UInt8(ascii: "`") {
        run += 1
        longest = max(longest, run)
      } else {
        run = 0
      }
    }
    let fence = String(repeating: "`", count: max(3, longest + 1))
    return "\(fence)svg\n\(body)\n\(fence)"
  }
}

enum Scan {
  static let lt = UInt8(ascii: "<")
  static let gt = UInt8(ascii: ">")

  static func isSpace(_ byte: UInt8) -> Bool {
    byte == 0x20 || byte == 0x09 || byte == 0x0A || byte == 0x0D || byte == 0x0C || byte == 0x0B
  }

  static func skipWhitespace(_ text: [UInt8], _ from: Int) -> Int {
    var at = from
    while at < text.count, isSpace(text[at]) { at += 1 }
    return at
  }

  static func starts(_ text: [UInt8], _ prefix: String, at: Int, caseInsensitive: Bool = false) -> Bool {
    let bytes = Array(prefix.utf8)
    guard at >= 0, at + bytes.count <= text.count else { return false }
    for (offset, byte) in bytes.enumerated() {
      let other = text[at + offset]
      if caseInsensitive {
        if lower(other) != lower(byte) { return false }
      } else if other != byte {
        return false
      }
    }
    return true
  }

  static func lower(_ byte: UInt8) -> UInt8 {
    (byte >= 0x41 && byte <= 0x5A) ? byte + 0x20 : byte
  }

  static func indexOf(_ text: [UInt8], _ needle: String, from: Int) -> Int {
    let bytes = Array(needle.utf8)
    guard !bytes.isEmpty, from >= 0 else { return -1 }
    var at = from
    while at + bytes.count <= text.count {
      if text[at] == bytes[0], starts(text, needle, at: at) { return at }
      at += 1
    }
    return -1
  }

  static func skipMarkup(_ text: [UInt8], _ lt: Int) -> Int? {
    if starts(text, "<!--", at: lt) {
      let body = lt + 4
      if starts(text, ">", at: body) { return body + 1 }
      if starts(text, "->", at: body) { return body + 2 }
      var at = body
      while at < text.count {
        if starts(text, "--!>", at: at) { return at + 4 }
        if starts(text, "-->", at: at) { return at + 3 }
        at += 1
      }
      return -1
    }
    if starts(text, "<![CDATA[", at: lt) {
      let end = indexOf(text, "]]>", from: lt + 9)
      return end < 0 ? -1 : end + 3
    }
    if starts(text, "<!", at: lt) || starts(text, "<?", at: lt) {
      let end = indexOf(text, ">", from: lt + 2)
      return end < 0 ? -1 : end + 1
    }
    return nil
  }

  static func isSvgRoot(_ text: [UInt8], _ at: Int) -> Bool {
    guard starts(text, "<svg", at: at, caseInsensitive: true), at + 4 < text.count else { return false }
    let next = text[at + 4]
    return isSpace(next) || next == UInt8(ascii: "/") || next == gt
  }

  static func svgEndTagEnd(_ text: [UInt8], from: Int) -> Int {
    var at = from
    var depth = 0
    while true {
      let ltAt = indexOf(text, "<", from: at)
      if ltAt < 0 { return -1 }
      if let skipped = skipMarkup(text, ltAt) {
        if skipped < 0 { return -1 }
        at = skipped
        continue
      }
      if isSvgRoot(text, ltAt) {
        let end = tagEnd(text, from: ltAt + 4)
        if end < 0 { return -1 }
        if text[end - 1] == UInt8(ascii: "/") {
          if depth == 0 { return end + 1 }
        } else {
          depth += 1
        }
        at = end + 1
        continue
      }
      if starts(text, "</svg", at: ltAt, caseInsensitive: true), ltAt + 5 < text.count {
        let next = text[ltAt + 5]
        if isSpace(next) || next == UInt8(ascii: "/") || next == gt {
          depth -= 1
          if depth <= 0 {
            var close = ltAt + 5
            while close < text.count, isSpace(text[close]) { close += 1 }
            return close < text.count && text[close] == gt ? close + 1 : -1
          }
          let end = tagEnd(text, from: ltAt + 5)
          if end < 0 { return -1 }
          at = end + 1
          continue
        }
      }
      at = ltAt + 1
    }
  }

  static func tagEnd(_ text: [UInt8], from: Int) -> Int {
    var at = from
    var quote: UInt8?
    while at < text.count {
      let byte = text[at]
      if let open = quote {
        if byte == open { quote = nil }
      } else if byte == UInt8(ascii: "\"") || byte == UInt8(ascii: "'") {
        quote = byte
      } else if byte == gt {
        return at
      }
      at += 1
    }
    return -1
  }

  static func lineAt(_ text: [UInt8], _ from: Int) -> Range<Int> {
    var end = from
    while end < text.count, text[end] != 0x0A { end += 1 }
    return from..<end
  }

  static func isBlank(_ line: [UInt8]) -> Bool {
    line.allSatisfy(isSpace)
  }

  static func startsWithTag(_ line: [UInt8]) -> Bool {
    var at = 0
    while at < line.count, at < 3, line[at] == 0x20 { at += 1 }
    return at < line.count && line[at] == lt
  }

  static func fenceMarker(_ line: [UInt8]) -> [UInt8]? {
    var at = 0
    while at < line.count, at < 3, line[at] == 0x20 { at += 1 }
    guard at < line.count, line[at] == UInt8(ascii: "`") || line[at] == UInt8(ascii: "~") else { return nil }
    let marker = line[at]
    var end = at
    while end < line.count, line[end] == marker { end += 1 }
    return end - at >= 3 ? Array(line[at..<end]) : nil
  }

  static func fenceLineEnd(_ line: [UInt8]) -> Int? {
    var at = 0
    while at < line.count, at < 3, line[at] == 0x20 { at += 1 }
    guard let marker = fenceMarker(line) else { return nil }
    return at + marker.count
  }

  static func closesFence(_ line: [UInt8], marker: [UInt8]) -> Bool {
    guard let found = fenceMarker(line), let end = fenceLineEnd(line), let first = marker.first else { return false }
    return found[0] == first && found.count >= marker.count && isBlank(Array(line[end...]))
  }
}
