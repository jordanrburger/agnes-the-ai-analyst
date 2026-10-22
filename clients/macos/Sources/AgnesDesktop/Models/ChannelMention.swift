import AgnesCore
import Foundation

public struct ChannelMentionOption: Identifiable, Equatable, Sendable {
  public enum Kind: String, Equatable, Sendable {
    case agent
    case person
  }

  public let kind: Kind
  public let handle: String
  public let name: String
  public let detail: String?
  public let isDisabled: Bool

  public var id: String { kind.rawValue + ":" + handle }
  public var token: String { "@" + handle }
}

public struct ChannelMentionContext: Equatable, Sendable {
  public let query: String
  public let range: Range<String.Index>
}

public struct ChannelMentionInsertion: Equatable, Sendable {
  public let text: String
  public let selection: NSRange
}

public enum ChannelMention {
  static let maxQueryLength = 64

  private static let resolvableHandle = try? NSRegularExpression(
    pattern:
      #"^(?:[\p{L}\p{N}_.+-]|(?<=[\p{L}\p{N}_])'(?=[\p{L}\p{N}_]))+(?:@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)+)?$"#
  )

  public static func options(channel: ChannelDetail?, members: [ChannelMember])
    -> [ChannelMentionOption]
  {
    var result: [ChannelMentionOption] = []
    let reserved = channel?.agentSlug?.lowercased() ?? ""
    if let channel, let slug = channel.agentSlug, !slug.isEmpty {
      result.append(
        ChannelMentionOption(
          kind: .agent, handle: slug, name: channel.displayAgentName, detail: nil,
          isDisabled: channel.isArchived || channel.canAskAgent == false))
    }
    var localCounts: [String: Int] = [:]
    for member in members {
      if let local = member.emailLocalPart { localCounts[local, default: 0] += 1 }
    }
    for member in members where member.userID != channel?.viewerUserID {
      guard let email = member.email, let local = member.emailLocalPart else { continue }
      let handle = (localCounts[local] ?? 0) > 1 || local == reserved ? email.lowercased() : local
      guard isResolvable(handle) else { continue }
      result.append(
        ChannelMentionOption(
          kind: .person, handle: handle, name: member.displayName, detail: email, isDisabled: false))
    }
    return result
  }

  static func isResolvable(_ handle: String) -> Bool {
    guard let resolvableHandle else { return false }
    let range = NSRange(handle.startIndex..., in: handle)
    return resolvableHandle.firstMatch(in: handle, range: range) != nil
  }

  public static func fold(_ text: String) -> String {
    text.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: nil)
      .lowercased()
  }

  private static func words(_ text: String) -> [String] {
    let folded = fold(text)
    let parts = folded.split { !$0.isLetter && !$0.isNumber }.map(String.init)
    return [folded] + parts
  }

  public static func matches(_ option: ChannelMentionOption, query: String) -> Bool {
    let terms = fold(query).split(whereSeparator: \.isWhitespace).map(String.init)
    guard !terms.isEmpty else { return true }
    let candidates = words(option.handle) + words(option.name)
    return terms.allSatisfy { term in candidates.contains { $0.hasPrefix(term) } }
  }

  public static func filter(_ options: [ChannelMentionOption], query: String)
    -> [ChannelMentionOption]
  {
    options.filter { matches($0, query: query) }
  }

  private static func isTokenCharacter(_ character: Character) -> Bool {
    character.isLetter || character.isNumber || "_.+-'@".contains(character)
  }

  private static func mayPrecedeMention(_ character: Character) -> Bool {
    !(character.isLetter || character.isNumber || character == "_" || character == "@"
      || character == ".")
  }

  public static func context(in text: String, selection: NSRange) -> ChannelMentionContext? {
    guard selection.length == 0, let caretRange = Range(selection, in: text) else { return nil }
    let caret = caretRange.lowerBound
    var runStart = caret
    while runStart > text.startIndex, isTokenCharacter(text[text.index(before: runStart)]) {
      runStart = text.index(before: runStart)
    }
    var index = runStart
    while index < caret {
      if text[index] == "@",
        index == text.startIndex || mayPrecedeMention(text[text.index(before: index)])
      {
        let query = text[text.index(after: index)..<caret]
        guard query.count <= maxQueryLength else { return nil }
        return ChannelMentionContext(query: String(query), range: index..<caret)
      }
      index = text.index(after: index)
    }
    return nil
  }

  public static func menuItems(
    _ options: [ChannelMentionOption], text: String, selection: NSRange
  ) -> [ChannelMentionOption]? {
    guard let context = context(in: text, selection: selection) else { return nil }
    return filter(options, query: context.query)
  }

  public static func inserting(
    _ option: ChannelMentionOption, into text: String, selection: NSRange
  ) -> ChannelMentionInsertion? {
    guard let context = context(in: text, selection: selection) else { return nil }
    let prefix = String(text[..<context.range.lowerBound]) + option.token
    let suffix = String(text[context.range.upperBound...])
    let separator = suffix.first?.isWhitespace == true ? "" : " "
    let caret = (prefix as NSString).length + 1
    return ChannelMentionInsertion(
      text: prefix + separator + suffix, selection: NSRange(location: caret, length: 0))
  }
}
