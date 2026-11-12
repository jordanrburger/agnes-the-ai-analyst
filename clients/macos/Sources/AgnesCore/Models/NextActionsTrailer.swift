import Foundation

public enum NextActionsTrailer {
  public struct Result: Equatable, Sendable {
    public let text: String
    public let actions: [String]

    public init(text: String, actions: [String]) {
      self.text = text
      self.actions = actions
    }
  }

  private static let opener = "```next_actions"
  private static let closer = "```"
  private static let sourcesOpener = "```sources"

  public static func parse(_ rawSource: String) -> Result {
    let source = rawSource.replacingOccurrences(of: "\r\n", with: "\n")
    var searchStart = source.startIndex

    while let opening = source.range(
      of: opener, options: .caseInsensitive, range: searchStart..<source.endIndex)
    {
      var headerEnd = opening.upperBound
      while headerEnd < source.endIndex,
        source[headerEnd] == " " || source[headerEnd] == "\t" || source[headerEnd] == "\r"
      {
        headerEnd = source.index(after: headerEnd)
      }
      guard headerEnd < source.endIndex, source[headerEnd] == "\n" else {
        searchStart = opening.upperBound
        continue
      }

      let bodyStart = source.index(after: headerEnd)
      guard let closing = source.range(of: closer, range: bodyStart..<source.endIndex) else {
        return Result(text: rawSource, actions: [])
      }
      let rest = source[closing.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines)
      guard rest.isEmpty || isCompleteSourcesBlock(rest) else {
        searchStart = opening.upperBound
        continue
      }

      let body = String(source[bodyStart..<closing.lowerBound])
      let prose = String(source[..<opening.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
      return Result(
        text: [prose, rest].filter { !$0.isEmpty }.joined(separator: "\n\n"),
        actions: actions(in: body)
      )
    }

    return Result(text: rawSource, actions: [])
  }

  private static func isCompleteSourcesBlock(_ text: String) -> Bool {
    let lines = text.split(separator: "\n", omittingEmptySubsequences: false)
    guard lines.count >= 2,
      lines[0].trimmingCharacters(in: .whitespaces).lowercased() == sourcesOpener,
      lines[lines.count - 1].trimmingCharacters(in: .whitespaces) == closer
    else { return false }
    return !lines.dropFirst().dropLast().contains { $0.trimmingCharacters(in: .whitespaces).hasPrefix(closer) }
  }

  private static func actions(in body: String) -> [String] {
    body
      .split(separator: "\n", omittingEmptySubsequences: false)
      .compactMap { line -> String? in
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("- ") else { return nil }
        let action = String(trimmed.dropFirst(2)).trimmingCharacters(in: .whitespaces)
        return action.isEmpty ? nil : action
      }
  }
}
