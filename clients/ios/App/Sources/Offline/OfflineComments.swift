import AgnesCore
import Foundation

enum WaitingStep: Equatable {
  case here
  case savedPage
  case livePage
  case online

  static func of(here: Bool, pageID: String?, saved: OfflineManifest?, live: Bool) -> WaitingStep {
    if here { return .here }
    if let saved, saved.document(pageID: pageID) != nil { return .savedPage }
    return live ? .livePage : .online
  }
}

enum OfflineCommentLimits {
  static let notice = 64 * 1024
  static let answer = 8 * 1024 * 1024
  static let threads = 500
  static let page = 2 * 1024 * 1024
  static let copy = 8 * 1024 * 1024
}

struct OfflineCommentSet: Codable, Equatable, Sendable {
  let pageID: String?
  let version: Int
  let threads: [CommentThread]
  let omitted: Int
}

struct OfflineComments: Codable, Equatable, Sendable {
  static let currentSchema = 1

  var schema = Self.currentSchema
  let readAt: Date
  let seesEveryone: Bool
  let mayComment: Bool
  var pages: [OfflineCommentSet]
  var tooLarge: Bool?

  var isEmpty: Bool { pages.allSatisfy { $0.threads.isEmpty } }

  func page(_ pageID: String?) -> OfflineCommentPage? {
    guard let found = pages.first(where: { $0.pageID == pageID }) else {
      guard tooLarge == true else { return nil }
      return OfflineCommentPage(
        listing: CommentListing(threads: [], seesEveryone: true, mayComment: true, mayModerate: false), readAt: nil,
        version: nil, omitted: 0, tooLarge: true)
    }
    return OfflineCommentPage(
      listing: CommentListing(
        threads: found.threads, seesEveryone: seesEveryone, mayComment: mayComment, mayModerate: false),
      readAt: readAt, version: found.version, omitted: found.omitted,
      tooLarge: tooLarge == true)
  }

  func keeping(_ manifest: OfflineManifest) -> OfflineComments {
    var kept = self
    kept.pages = pages.filter { manifest.document(pageID: $0.pageID) != nil }
    return kept
  }

  static func of(_ listing: CommentListing, manifest: OfflineManifest, at date: Date) throws -> OfflineComments {
    var left = OfflineCommentLimits.copy
    var pages: [OfflineCommentSet] = []
    for document in manifest.documents {
      let mine = listing.threads.filter { manifest.owns($0, pageID: document.pageID) }
      let trimmed = try trim(mine, limit: min(left, OfflineCommentLimits.page))
      left -= trimmed.bytes
      pages.append(
        OfflineCommentSet(
          pageID: document.pageID, version: document.version, threads: trimmed.kept,
          omitted: mine.count - trimmed.kept.count))
    }
    return OfflineComments(
      readAt: date, seesEveryone: listing.seesEveryone, mayComment: listing.mayComment, pages: pages)
  }

  private static func trim(_ threads: [CommentThread], limit: Int) throws -> (kept: [CommentThread], bytes: Int) {
    var chosen: Set<String> = []
    var bytes = 0
    for thread in threads.filter({ $0.shelf == .open }) + threads.filter({ $0.shelf != .open }) {
      guard chosen.count < OfflineCommentLimits.threads else { break }
      let size = try JSONEncoder().encode(thread).count
      guard bytes + size <= limit else { continue }
      bytes += size
      chosen.insert(thread.id)
    }
    return (threads.filter { chosen.contains($0.id) }, bytes)
  }
}

struct OfflineCommentPage: Equatable, Sendable {
  let listing: CommentListing
  let readAt: Date?
  let version: Int?
  let omitted: Int
  var tooLarge = false
}

extension OfflineManifest {
  func owns(_ thread: CommentThread, pageID: String?) -> Bool {
    let refs = [thread.pageID, thread.pageCanonicalID].compactMap { $0 }
    guard let pageID else {
      return thread.pageID == nil || refs.contains(Self.home) || refs.contains { $0 == homeID }
    }
    return refs.contains(pageID)
  }
}

struct OfflineCommentsBackend: CommentsBackend {
  private var closed: APIError { .transport(OfflineText.noConnection) }

  func comments(artifactID: String, pageID: String?) async throws -> CommentListing { throw closed }
  func allComments(artifactID: String) async throws -> CommentListing { throw closed }
  func comment(artifactID: String, threadID: String) async throws -> CommentThread { throw closed }
  func postComment(_ target: CommentTarget, body: String, mentions: [String]) async throws { throw closed }
  func postReply(artifactID: String, threadID: String, body: String, mentions: [String]) async throws { throw closed }
  func setCommentStatus(
    artifactID: String, threadID: String, status: CommentStatus, addressedIn: Int?, note: String?
  ) async throws { throw closed }
  func mentionable(artifactID: String, query: String, threadID: String?) async throws -> [CommentPerson] {
    throw closed
  }
  func commentHeadVersion(artifactID: String, pageID: String?) async throws -> Int? { throw closed }
  func accountID() async throws -> String { throw closed }
  func takesLaterComments(artifactID: String) async throws -> Bool { throw closed }
}
