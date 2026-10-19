import Foundation

/// Splits an agent answer into the prose the reader sees and the follow-up
/// prompts the composer offers as chips.
///
/// Only a **complete, trailing** fenced block is lifted. A half-open fence (a
/// streamed answer mid-emission) or a block with content after it stays in the
/// text: hiding prose the model actually wrote would be worse than showing a
/// few seconds of wire format.
///
/// "Trailing" allows one exception: the agent reply format ends a sourced
/// answer with a `sources` block right after `next_actions`. A complete
/// `sources` block followed only by whitespace still leaves the actions as
/// the trailer; the `sources` block itself stays in the visible text.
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
    // Normalize CRLF to LF before any Character-level scanning below. Swift's
    // `String` is a collection of extended grapheme clusters, and `"\r\n"` is
    // one such cluster — comparing `source[i] == "\r"` or `== "\n"` character
    // by character never matches inside a CRLF pair. Collapsing it up front
    // keeps the rest of this scan correct without switching to a scalar view.
    let source = rawSource.replacingOccurrences(of: "\r\n", with: "\n")
    var searchStart = source.startIndex

    while let opening = source.range(
      of: opener, options: .caseInsensitive, range: searchStart..<source.endIndex)
    {
      // The opener must be its own line: `[ \t]*\r?\n` after the marker.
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
        // Unclosed: leave everything visible, byte-for-byte as received.
        return Result(text: rawSource, actions: [])
      }
      // Trailing only: anything but whitespace, or one complete `sources`
      // block, after the fence means the model kept writing, so this is not
      // the answer's trailer.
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

  /// `text` (already trimmed) is exactly one fenced `sources` block: an
  /// opener on its own line, a body, and a closing fence that ends the text.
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
