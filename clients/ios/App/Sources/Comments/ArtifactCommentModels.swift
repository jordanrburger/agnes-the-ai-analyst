import AgnesCore
import Foundation

enum CommentStatus: String, Codable, CaseIterable, Identifiable, Sendable {
  case open
  case addressed
  case dismissed

  var id: String { rawValue }

  var title: String {
    switch self {
    case .open: CommentText.open
    case .addressed: CommentText.addressed
    case .dismissed: CommentText.dismissed
    }
  }
}

struct CommentReply: Identifiable, Codable, Equatable, Sendable {
  let id: String
  let body: String
  let authorID: String?
  let authorName: String
  let createdAt: String?
  var mentions: [String]?

  static func decode(_ value: JSONValue) -> CommentReply? {
    guard let id = commentText(value["id"]) else { return nil }
    return CommentReply(
      id: id,
      body: value["body"]?.stringValue ?? "",
      authorID: commentText(value["author_user_id"]),
      authorName: commentText(value["author_name"]) ?? CommentText.unknownAuthor,
      createdAt: commentText(value["created_at"]), mentions: commentMentions(value))
  }
}

struct CommentThread: Identifiable, Codable, Equatable, Sendable {
  let id: String
  let pageID: String?
  let pageCanonicalID: String?
  let version: Int?
  let quote: String?
  let title: String?
  let body: String
  let authorName: String
  let createdAt: String?
  let status: CommentStatus?
  let addressedInVersion: Int?
  let statusNote: String?
  let origin: String?
  let mine: Bool
  var stale: Bool
  let replies: [CommentReply]
  var prefix = ""
  var suffix = ""
  var mentions: [String]?

  var isPassage: Bool { quote != nil }
  var anchor: PassageAnchor? { quote.map { PassageAnchor(exact: $0, prefix: prefix, suffix: suffix) } }
  var shelf: CommentStatus { status ?? .open }

  static func decode(_ value: JSONValue) -> CommentThread? {
    guard let id = commentText(value["id"]) else { return nil }
    let passage = value["selector"]?.objectValue != nil || value["kind"]?.stringValue == "passage"
    return CommentThread(
      id: id,
      pageID: commentText(value["page_id"]),
      pageCanonicalID: commentText(value["page_canonical_id"]),
      version: value["version_number"]?.intValue,
      quote: passage ? value["selector"]?["exact"]?.stringValue ?? "" : nil,
      title: commentText(value["title"]),
      body: value["body"]?.stringValue ?? "",
      authorName: commentText(value["author_name"]) ?? CommentText.unknownAuthor,
      createdAt: commentText(value["created_at"]),
      status: value["status"]?.stringValue.flatMap(CommentStatus.init(rawValue:)),
      addressedInVersion: value["addressed_in_version"]?.intValue,
      statusNote: commentText(value["status_note"]),
      origin: commentText(value["origin"]),
      mine: value["mine"]?.boolValue ?? false,
      stale: value["anchor_stale"]?.boolValue ?? false,
      replies: (value["replies"]?.arrayValue ?? []).compactMap(CommentReply.decode),
      prefix: value["selector"]?["prefix"]?.stringValue ?? "",
      suffix: value["selector"]?["suffix"]?.stringValue ?? "", mentions: commentMentions(value))
  }
}

struct CommentListing: Equatable, Sendable {
  var threads: [CommentThread]
  let seesEveryone: Bool
  let mayComment: Bool
  let mayModerate: Bool

  var passageMarks: [PassageMark] {
    threads.compactMap { thread in
      thread.anchor.map { PassageMark(id: thread.id, anchor: $0, open: thread.status == .open) }
    }
    .sorted { $0.open && !$1.open }
  }

  func threadID(for link: CommentLink) -> String? {
    switch link {
    case .list: nil
    case .thread(let id): threads.first { $0.id == id }?.id
    case .reply(let id): threads.first { $0.replies.contains { $0.id == id } }?.id
    }
  }

  var openCount: Int { threads.filter { $0.status == .open }.count }

  func passages(_ status: CommentStatus) -> [CommentThread] {
    threads.filter { $0.isPassage && $0.shelf == status }
  }

  func documents(_ status: CommentStatus) -> [CommentThread] {
    threads.filter { !$0.isPassage && $0.shelf == status }
  }

  static func decode(_ value: JSONValue) -> CommentListing? {
    guard let rows = value["data"]?.arrayValue else { return nil }
    return CommentListing(
      threads: rows.compactMap(CommentThread.decode).filter { $0.origin == nil || $0.origin == "comment" }.reversed(),
      seesEveryone: value["scope"]?.stringValue == "all",
      mayComment: value["may_comment"]?.boolValue ?? false,
      mayModerate: value["may_moderate"]?.boolValue ?? false)
  }
}

struct CommentPerson: Identifiable, Equatable, Codable, Sendable {
  let id: String
  let name: String
  let email: String?

  static func decode(_ value: JSONValue) -> CommentPerson? {
    guard let id = commentText(value["user_id"]) else { return nil }
    let email = commentText(value["email"])
    return CommentPerson(id: id, name: commentText(value["name"]) ?? email ?? id, email: email)
  }
}

struct CommentTarget: Equatable, Sendable {
  let artifactID: String
  let artifactTitle: String
  let pageID: String?
  let pageTitle: String
  var version: Int
  var anchor: PassageAnchor? = nil

  func matches(_ thread: CommentThread) -> Bool {
    guard thread.anchor == anchor, thread.mine, thread.version == version else { return false }
    guard let pageID else { return thread.pageID == nil || thread.pageID == "home" }
    return thread.pageID == pageID || thread.pageCanonicalID == pageID
  }
}

enum CommentAction: Hashable, Sendable {
  case markAddressed
  case dismiss
  case reopen
  case withdraw

  static func available(_ thread: CommentThread, mayModerate: Bool) -> [CommentAction] {
    guard let status = thread.status else { return [] }
    if mayModerate { return status == .open ? [.markAddressed, .dismiss] : [.reopen] }
    return thread.mine && status == .open ? [.withdraw] : []
  }

  var result: CommentStatus {
    switch self {
    case .markAddressed: .addressed
    case .dismiss, .withdraw: .dismissed
    case .reopen: .open
    }
  }
}

enum CommentLimits {
  static let replyCharacters = 10_000
  static let documentBytes = 200 * 1024
  static let noteCharacters = 500
  static let mentions = 20
}

enum CommentMarkdown {
  static func blocks(_ text: String) -> [AgentMarkdownBlock] {
    ParsedMarkdownCache.shared.blocks(text, rich: false).map(inert)
  }

  static func inert(_ block: AgentMarkdownBlock) -> AgentMarkdownBlock {
    switch block {
    case .code(_, let content): return .code(language: nil, content: content)
    case .svg(let source): return .code(language: nil, content: source)
    case .image(let alt, let source, _): return .paragraph(alt.isEmpty ? source : alt)
    case .quoteBlocks(let inner): return .quoteBlocks(inner.map(inert))
    case .list(let ordered, let items):
      return .list(
        ordered: ordered,
        items: items.map { item in
          var plain = item
          plain.children = item.children.map(inert)
          return plain
        })
    case .heading, .paragraph, .quote, .table, .divider: return block
    }
  }

  static func mayOpen(_ url: URL) -> Bool {
    switch url.scheme?.lowercased() {
    case "https": url.host?.isEmpty == false && url.user == nil && url.password == nil
    case "mailto": true
    default: false
    }
  }
}

enum MentionToken {
  static func query(_ text: String) -> String? {
    guard let at = text.lastIndex(of: "@") else { return nil }
    let query = text[text.index(after: at)...]
    guard (1...40).contains(query.count), !query.contains(where: \.isWhitespace) else { return nil }
    if at > text.startIndex, !text[text.index(before: at)].isWhitespace { return nil }
    return String(query)
  }

  static func completing(_ text: String, with label: String) -> String {
    guard let query = query(text) else { return text }
    return String(text.dropLast(query.count + 1)) + "@" + label + " "
  }

  static func named(_ people: [CommentPerson], in text: String) -> [CommentPerson] {
    var rest = text
    var left: [String: Int] = [:]
    for label in Set(people.map(\.name)).sorted(by: { $0.count > $1.count }) {
      left[label] = takeAll("@" + label, from: &rest)
    }
    return people.filter { person in
      guard let count = left[person.name], count > 0 else { return false }
      left[person.name] = count - 1
      return true
    }
  }

  private static func takeAll(_ token: String, from text: inout String) -> Int {
    var count = 0
    var start = text.startIndex
    while let range = text.range(of: token, options: .literal, range: start..<text.endIndex) {
      let before = range.lowerBound > text.startIndex ? text[text.index(before: range.lowerBound)] : " "
      let after = range.upperBound < text.endIndex ? text[range.upperBound] : " "
      if isWord(before) || isWord(after) {
        start = range.upperBound
        continue
      }
      let offset = text.distance(from: text.startIndex, to: range.lowerBound)
      text.replaceSubrange(range, with: " ")
      start = text.index(text.startIndex, offsetBy: offset)
      count += 1
    }
    return count
  }

  private static func isWord(_ character: Character) -> Bool {
    character.isLetter || character.isNumber || character == "_"
  }
}

private func commentMentions(_ value: JSONValue) -> [String]? {
  value["mentions"]?.arrayValue.map { $0.compactMap { $0["user_id"]?.stringValue } }
}

private func commentText(_ value: JSONValue?) -> String? {
  guard let trimmed = value?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
  else { return nil }
  return trimmed
}
