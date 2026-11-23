import Foundation

public struct AgentMarkdownListItem: Equatable, Sendable {
  public let level: Int
  public let ordinal: Int?
  public let text: String
  public var checked: Bool?
  public var children: [AgentMarkdownBlock]

  public init(
    level: Int, ordinal: Int?, text: String, checked: Bool? = nil, children: [AgentMarkdownBlock] = []
  ) {
    self.level = level
    self.ordinal = ordinal
    self.text = text
    self.checked = checked
    self.children = children
  }
}

public enum AgentMarkdownBlock: Equatable, Sendable {
  case heading(level: Int, text: String)
  case paragraph(String)
  case list(ordered: Bool, items: [AgentMarkdownListItem])
  case quote(String)
  case code(language: String?, content: String)
  case table(headers: [String], rows: [[String]])
  case divider
  case svg(String)
  case image(alt: String, source: String, link: String?)
  case quoteBlocks([AgentMarkdownBlock])
}

public enum AgentMarkdownParser {
  public static func parse(_ markdown: String, rich: Bool = false) -> [AgentMarkdownBlock] {
    let normalized =
      markdown
      .replacingOccurrences(of: "\r\n", with: "\n")
      .replacingOccurrences(of: "\r", with: "\n")
    let lines = normalized.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)

    var blocks: [AgentMarkdownBlock] = []
    var index = 0

    while index < lines.count {
      let line = lines[index]
      let trimmed = line.trimmingCharacters(in: .whitespaces)

      if trimmed.isEmpty {
        index += 1
        continue
      }

      if let fence = fence(in: line) {
        let parsed = parseCodeBlock(lines: lines, startingAt: index, fence: fence)
        blocks.append(rich ? richCode(parsed.block) : parsed.block)
        index = parsed.nextIndex
        continue
      }

      if isTable(at: index, in: lines) {
        let parsed = parseTable(lines: lines, startingAt: index)
        blocks.append(parsed.block)
        index = parsed.nextIndex
        continue
      }

      if let heading = heading(in: line) {
        blocks.append(.heading(level: heading.level, text: heading.text))
        index += 1
        continue
      }

      if isDivider(line) {
        blocks.append(.divider)
        index += 1
        continue
      }

      if let firstItem = listItem(in: line) {
        let parsed =
          rich
          ? parseRichList(lines: lines, startingAt: index, firstItem: firstItem)
          : parseList(lines: lines, startingAt: index, firstItem: firstItem)
        blocks.append(parsed.block)
        index = parsed.nextIndex
        continue
      }

      if isQuote(line) {
        let parsed = parseQuote(lines: lines, startingAt: index, rich: rich)
        blocks.append(parsed.block)
        index = parsed.nextIndex
        continue
      }

      let parsed = parseParagraph(lines: lines, startingAt: index)
      if rich, case .paragraph(let text) = parsed.block {
        blocks.append(contentsOf: splitImages(text))
      } else {
        blocks.append(parsed.block)
      }
      index = parsed.nextIndex
    }

    return blocks
  }

  private struct Fence {
    let marker: String
    let language: String?
  }

  private struct ParsedListItem {
    let ordered: Bool
    let item: AgentMarkdownListItem
  }

  private static func fence(in line: String) -> Fence? {
    let trimmed = line.trimmingCharacters(in: .whitespaces)
    guard let markerCharacter = trimmed.first, markerCharacter == "`" || markerCharacter == "~"
    else {
      return nil
    }

    let marker = String(trimmed.prefix { $0 == markerCharacter })
    guard marker.count >= 3 else { return nil }

    let info = trimmed.dropFirst(marker.count).trimmingCharacters(in: .whitespaces)
    return Fence(marker: marker, language: info.isEmpty ? nil : info)
  }

  private static func parseCodeBlock(
    lines: [String],
    startingAt start: Int,
    fence: Fence
  ) -> (block: AgentMarkdownBlock, nextIndex: Int) {
    var content: [String] = []
    var index = start + 1

    while index < lines.count {
      let trimmed = lines[index].trimmingCharacters(in: .whitespaces)
      if trimmed.hasPrefix(fence.marker) {
        let suffix = trimmed.dropFirst(fence.marker.count).trimmingCharacters(in: .whitespaces)
        if suffix.isEmpty {
          return (
            .code(language: fence.language, content: content.joined(separator: "\n")), index + 1
          )
        }
      }
      content.append(lines[index])
      index += 1
    }

    return (.code(language: fence.language, content: content.joined(separator: "\n")), index)
  }

  private static func heading(in line: String) -> (level: Int, text: String)? {
    let trimmed = line.trimmingCharacters(in: .whitespaces)
    let hashes = trimmed.prefix { $0 == "#" }
    guard (1...6).contains(hashes.count) else { return nil }

    let remainder = trimmed.dropFirst(hashes.count)
    guard remainder.first?.isWhitespace == true else { return nil }
    return (hashes.count, remainder.trimmingCharacters(in: .whitespaces))
  }

  private static func isDivider(_ line: String) -> Bool {
    let compact = line.filter { !$0.isWhitespace }
    guard compact.count >= 3, let marker = compact.first, "-*_".contains(marker) else {
      return false
    }
    return compact.allSatisfy { $0 == marker }
  }

  private static func listItem(in line: String) -> ParsedListItem? {
    var columns = 0
    var contentStart = line.startIndex
    while contentStart < line.endIndex, line[contentStart].isWhitespace {
      columns += line[contentStart] == "\t" ? 2 : 1
      contentStart = line.index(after: contentStart)
    }

    let content = line[contentStart...]
    guard !content.isEmpty else { return nil }
    let level = columns / 2

    if let marker = content.first, "-*+".contains(marker) {
      let afterMarker = content.index(after: content.startIndex)
      guard afterMarker < content.endIndex, content[afterMarker].isWhitespace else { return nil }
      let text = content[afterMarker...].trimmingCharacters(in: .whitespaces)
      return ParsedListItem(
        ordered: false,
        item: AgentMarkdownListItem(level: level, ordinal: nil, text: text)
      )
    }

    let digits = content.prefix { $0.isNumber }
    guard !digits.isEmpty, let ordinal = Int(digits) else { return nil }
    let punctuationIndex = content.index(content.startIndex, offsetBy: digits.count)
    guard punctuationIndex < content.endIndex,
      content[punctuationIndex] == "." || content[punctuationIndex] == ")"
    else {
      return nil
    }
    let afterPunctuation = content.index(after: punctuationIndex)
    guard afterPunctuation < content.endIndex, content[afterPunctuation].isWhitespace else {
      return nil
    }
    let text = content[afterPunctuation...].trimmingCharacters(in: .whitespaces)
    return ParsedListItem(
      ordered: true,
      item: AgentMarkdownListItem(level: level, ordinal: ordinal, text: text)
    )
  }

  private static func parseList(
    lines: [String],
    startingAt start: Int,
    firstItem: ParsedListItem
  ) -> (block: AgentMarkdownBlock, nextIndex: Int) {
    var items: [AgentMarkdownListItem] = []
    var index = start

    while index < lines.count {
      guard let parsed = listItem(in: lines[index]), parsed.ordered == firstItem.ordered else {
        break
      }
      items.append(parsed.item)
      index += 1

      while index < lines.count {
        let continuation = lines[index]
        guard !continuation.trimmingCharacters(in: .whitespaces).isEmpty,
          listItem(in: continuation) == nil,
          leadingWhitespace(in: continuation) > parsed.item.level * 2
        else { break }

        let extra = continuation.trimmingCharacters(in: .whitespaces)
        let previous = items.removeLast()
        items.append(
          AgentMarkdownListItem(
            level: previous.level,
            ordinal: previous.ordinal,
            text: previous.text + " " + extra
          )
        )
        index += 1
      }
    }

    return (.list(ordered: firstItem.ordered, items: items), index)
  }

  private static func leadingWhitespace(in line: String) -> Int {
    var columns = 0
    for character in line {
      guard character.isWhitespace else { break }
      columns += character == "\t" ? 2 : 1
    }
    return columns
  }

  private static func isQuote(_ line: String) -> Bool {
    line.trimmingCharacters(in: .whitespaces).hasPrefix(">")
  }

  private static func parseQuote(
    lines: [String],
    startingAt start: Int,
    rich: Bool = false
  ) -> (block: AgentMarkdownBlock, nextIndex: Int) {
    var quoted: [String] = []
    var index = start

    while index < lines.count {
      let trimmed = lines[index].trimmingCharacters(in: .whitespaces)
      guard trimmed.hasPrefix(">") else { break }
      if rich {
        let line = lines[index].drop { $0 == " " || $0 == "\t" }.dropFirst()
        quoted.append(String(line.first == " " ? line.dropFirst() : line))
      } else {
        quoted.append(trimmed.dropFirst().trimmingCharacters(in: .whitespaces))
      }
      index += 1
    }

    if rich {
      let inner = parse(quoted.joined(separator: "\n"), rich: true)
      if inner.count == 1, case .paragraph(let text) = inner[0] { return (.quote(text), index) }
      return (inner.isEmpty ? .quote("") : .quoteBlocks(inner), index)
    }
    return (.quote(quoted.joined(separator: "\n")), index)
  }

  private static func parseParagraph(
    lines: [String],
    startingAt start: Int
  ) -> (block: AgentMarkdownBlock, nextIndex: Int) {
    var paragraph: [String] = []
    var index = start

    while index < lines.count {
      let line = lines[index]
      guard !line.trimmingCharacters(in: .whitespaces).isEmpty else { break }
      if index > start, startsBlock(at: index, in: lines) { break }
      paragraph.append(line)
      index += 1
    }

    var text = ""
    for (offset, line) in paragraph.enumerated() {
      let hardBreak = line.hasSuffix("  ")
      let rawValue = hardBreak ? String(line.dropLast(2)) : line
      let value = rawValue.trimmingCharacters(in: .whitespaces)
      if offset > 0 {
        text += paragraph[offset - 1].hasSuffix("  ") ? "\n" : " "
      }
      text += value
    }
    return (.paragraph(text), index)
  }

  private static func startsBlock(at index: Int, in lines: [String]) -> Bool {
    let line = lines[index]
    return fence(in: line) != nil
      || heading(in: line) != nil
      || isDivider(line)
      || listItem(in: line) != nil
      || isQuote(line)
      || isTable(at: index, in: lines)
  }

  private static func isTable(at index: Int, in lines: [String]) -> Bool {
    guard index + 1 < lines.count else { return false }
    let headers = tableCells(in: lines[index])
    let separator = tableCells(in: lines[index + 1])
    return headers.count >= 2
      && headers.count == separator.count
      && separator.allSatisfy(isTableSeparator)
  }

  private static func parseTable(
    lines: [String],
    startingAt start: Int
  ) -> (block: AgentMarkdownBlock, nextIndex: Int) {
    let headers = tableCells(in: lines[start])
    var rows: [[String]] = []
    var index = start + 2

    while index < lines.count {
      let line = lines[index]
      guard !line.trimmingCharacters(in: .whitespaces).isEmpty else { break }
      var cells = tableCells(in: line)
      guard cells.count >= 2 else { break }
      if cells.count < headers.count {
        cells.append(contentsOf: repeatElement("", count: headers.count - cells.count))
      } else if cells.count > headers.count {
        cells = Array(cells.prefix(headers.count))
      }
      rows.append(cells)
      index += 1
    }

    return (.table(headers: headers, rows: rows), index)
  }

  private static func tableCells(in line: String) -> [String] {
    let trimmed = line.trimmingCharacters(in: .whitespaces)
    guard trimmed.contains("|") else { return [] }

    var cells: [String] = []
    var cell = ""
    var isEscaped = false
    var isInCode = false

    for character in trimmed {
      if isEscaped {
        cell.append(character)
        isEscaped = false
      } else if character == "\\" {
        cell.append(character)
        isEscaped = true
      } else if character == "`" {
        isInCode.toggle()
        cell.append(character)
      } else if character == "|", !isInCode {
        cells.append(cell.trimmingCharacters(in: .whitespaces))
        cell = ""
      } else {
        cell.append(character)
      }
    }
    cells.append(cell.trimmingCharacters(in: .whitespaces))

    if trimmed.hasPrefix("|"), cells.first?.isEmpty == true { cells.removeFirst() }
    if trimmed.hasSuffix("|"), cells.last?.isEmpty == true { cells.removeLast() }
    return cells
  }

  private static func isTableSeparator(_ cell: String) -> Bool {
    var value = cell.trimmingCharacters(in: .whitespaces)
    if value.hasPrefix(":") { value.removeFirst() }
    if value.hasSuffix(":") { value.removeLast() }
    return value.count >= 3 && value.allSatisfy { $0 == "-" }
  }
}

extension AgentMarkdownParser {
  public static func fenceLanguage(_ info: String?) -> String? {
    info?.split(whereSeparator: \.isWhitespace).first.map { $0.lowercased() }
  }

  private static func richCode(_ block: AgentMarkdownBlock) -> AgentMarkdownBlock {
    guard case .code(let language, let content) = block,
      let svg = SvgFence.document(language: fenceLanguage(language), body: content)
    else { return block }
    return .svg(svg)
  }

  enum InlinePiece: Equatable {
    case text(String)
    case image(alt: String, source: String, link: String?)
  }

  static func inlinePieces(_ text: String) -> [InlinePiece] {
    let characters = Array(text)
    var pieces: [InlinePiece] = []
    var plain = ""
    var index = 0
    func runLength(_ from: Int) -> Int {
      var end = from
      while end < characters.count, characters[end] == "`" { end += 1 }
      return end - from
    }
    while index < characters.count {
      let character = characters[index]
      if character == "\\", index + 1 < characters.count {
        plain.append(character)
        plain.append(characters[index + 1])
        index += 2
        continue
      }
      if character == "`" {
        let size = runLength(index)
        var probe = index + size
        var close: Int?
        while probe < characters.count {
          if characters[probe] == "`" {
            let length = runLength(probe)
            if length == size {
              close = probe
              break
            }
            probe += length
          } else {
            probe += 1
          }
        }
        let end = close.map { $0 + size } ?? index + size
        plain += String(characters[index..<end])
        index = end
        continue
      }
      if character == "[", index + 1 < characters.count, characters[index + 1] == "!",
        let image = image(in: characters, at: index + 1), image.end < characters.count, characters[image.end] == "]",
        let target = destination(in: characters, at: image.end + 1)
      {
        if !plain.isEmpty { pieces.append(.text(plain)) }
        plain = ""
        pieces.append(.image(alt: image.alt, source: image.source, link: target.value))
        index = target.end
        continue
      }
      if character == "!", let image = image(in: characters, at: index) {
        if !plain.isEmpty { pieces.append(.text(plain)) }
        plain = ""
        pieces.append(.image(alt: image.alt, source: image.source, link: nil))
        index = image.end
        continue
      }
      plain.append(character)
      index += 1
    }
    if !plain.isEmpty { pieces.append(.text(plain)) }
    return pieces
  }

  private static func image(in characters: [Character], at start: Int) -> (alt: String, source: String, end: Int)? {
    guard start + 1 < characters.count, characters[start] == "!", characters[start + 1] == "[" else { return nil }
    var index = start + 2
    var alt = ""
    while index < characters.count, characters[index] != "]" {
      if characters[index] == "[" || characters[index].isNewline { return nil }
      alt.append(characters[index])
      index += 1
    }
    guard index < characters.count, let target = destination(in: characters, at: index + 1) else { return nil }
    return (alt, target.value, target.end)
  }

  private static func destination(in characters: [Character], at start: Int) -> (value: String, end: Int)? {
    guard start < characters.count, characters[start] == "(" else { return nil }
    var index = start + 1
    while index < characters.count, characters[index] == " " { index += 1 }
    var value = ""
    if index < characters.count, characters[index] == "<" {
      index += 1
      while index < characters.count, characters[index] != ">" {
        if characters[index].isNewline { return nil }
        value.append(characters[index])
        index += 1
      }
      guard index < characters.count else { return nil }
      index += 1
    } else {
      while index < characters.count, characters[index] != ")", !characters[index].isWhitespace {
        value.append(characters[index])
        index += 1
      }
    }
    while index < characters.count, characters[index] == " " { index += 1 }
    if index < characters.count, characters[index] == "\"" || characters[index] == "'" {
      let quote = characters[index]
      index += 1
      while index < characters.count, characters[index] != quote { index += 1 }
      guard index < characters.count else { return nil }
      index += 1
      while index < characters.count, characters[index] == " " { index += 1 }
    }
    guard index < characters.count, characters[index] == ")", !value.isEmpty else { return nil }
    return (value, index + 1)
  }

  static func splitImages(_ text: String) -> [AgentMarkdownBlock] {
    guard text.contains("![") else { return [.paragraph(text)] }
    let pieces = inlinePieces(text)
    guard pieces.contains(where: { if case .image = $0 { return true } else { return false } }) else {
      return [.paragraph(text)]
    }
    return pieces.compactMap { piece in
      switch piece {
      case .text(let value):
        let trimmed = value.trimmingCharacters(in: .whitespaces)
        return trimmed.isEmpty ? nil : .paragraph(trimmed)
      case .image(let alt, let source, let link):
        return .image(alt: alt, source: source, link: link)
      }
    }
  }

  private static func withImages(_ item: AgentMarkdownListItem) -> AgentMarkdownListItem {
    let blocks = splitImages(item.text)
    guard blocks != [.paragraph(item.text)] else { return item }
    var text = ""
    var rest = blocks
    if case .paragraph(let first)? = blocks.first {
      text = first
      rest.removeFirst()
    }
    return AgentMarkdownListItem(
      level: item.level, ordinal: item.ordinal, text: text, checked: item.checked, children: rest + item.children)
  }

  private static func taskItem(_ item: AgentMarkdownListItem) -> AgentMarkdownListItem {
    let text = item.text
    for (prefix, checked) in [("[ ]", false), ("[x]", true), ("[X]", true)] where text.hasPrefix(prefix) {
      let rest = text.dropFirst(prefix.count)
      guard rest.isEmpty || rest.first?.isWhitespace == true else { continue }
      return AgentMarkdownListItem(
        level: item.level, ordinal: item.ordinal, text: rest.trimmingCharacters(in: .whitespaces), checked: checked)
    }
    return item
  }

  private static func contentIndent(of line: String) -> Int {
    let indent = leadingWhitespace(in: line)
    let content = line.drop { $0.isWhitespace }
    if let marker = content.first, "-*+".contains(marker) { return indent + 2 }
    let digits = content.prefix { $0.isNumber }
    return indent + digits.count + 2
  }

  private static func dedent(_ line: String, by columns: Int) -> String {
    var removed = 0
    var index = line.startIndex
    while index < line.endIndex, removed < columns, line[index].isWhitespace {
      removed += line[index] == "\t" ? 2 : 1
      index = line.index(after: index)
    }
    return String(line[index...])
  }

  private static func isBlank(_ line: String) -> Bool {
    line.trimmingCharacters(in: .whitespaces).isEmpty
  }

  private static func parseRichList(
    lines: [String],
    startingAt start: Int,
    firstItem: ParsedListItem
  ) -> (block: AgentMarkdownBlock, nextIndex: Int) {
    var items: [AgentMarkdownListItem] = []
    var index = start
    let baseLevel = firstItem.item.level

    while index < lines.count {
      if isBlank(lines[index]) {
        var next = index
        while next < lines.count, isBlank(lines[next]) { next += 1 }
        guard next < lines.count, let upcoming = listItem(in: lines[next]),
          upcoming.ordered == firstItem.ordered || upcoming.item.level > baseLevel
        else { break }
        index = next
        continue
      }
      guard let parsed = listItem(in: lines[index]),
        parsed.ordered == firstItem.ordered || parsed.item.level > baseLevel,
        parsed.item.level >= baseLevel
      else { break }
      let indent = contentIndent(of: lines[index])
      var item = taskItem(parsed.item)
      var text = item.text
      var childLines: [String] = []
      index += 1

      while index < lines.count {
        let line = lines[index]
        if isBlank(line) {
          var next = index
          while next < lines.count, isBlank(lines[next]) { next += 1 }
          guard next < lines.count, leadingWhitespace(in: lines[next]) >= indent, listItem(in: lines[next]) == nil
          else { break }
          childLines.append("")
          index += 1
          continue
        }
        let columns = leadingWhitespace(in: line)
        if fence(in: line) != nil, columns > parsed.item.level * 2 {
          let marker = fence(in: line)?.marker ?? "```"
          childLines.append(dedent(line, by: indent))
          index += 1
          while index < lines.count {
            let inner = lines[index]
            childLines.append(dedent(inner, by: indent))
            index += 1
            let trimmed = inner.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix(marker), trimmed.dropFirst(marker.count).trimmingCharacters(in: .whitespaces).isEmpty {
              break
            }
          }
          continue
        }
        if listItem(in: line) != nil { break }
        if columns >= indent, !childLines.isEmpty || isQuote(line) || heading(in: line) != nil {
          childLines.append(dedent(line, by: indent))
          index += 1
          continue
        }
        guard childLines.isEmpty, columns > parsed.item.level * 2 else { break }
        text += " " + line.trimmingCharacters(in: .whitespaces)
        index += 1
      }
      if text != item.text {
        item = AgentMarkdownListItem(level: item.level, ordinal: item.ordinal, text: text, checked: item.checked)
      }
      if !childLines.isEmpty {
        item.children = parse(childLines.joined(separator: "\n"), rich: true)
      }
      items.append(withImages(item))
    }

    return (.list(ordered: firstItem.ordered, items: items), index)
  }
}

public enum AgentInlineMarkdown {
  public static func attributedString(for source: String) -> AttributedString {
    let options = AttributedString.MarkdownParsingOptions(
      interpretedSyntax: .inlineOnlyPreservingWhitespace,
      failurePolicy: .returnPartiallyParsedIfPossible
    )
    return (try? AttributedString(markdown: source, options: options)) ?? AttributedString(source)
  }
}
