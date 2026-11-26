import Foundation

public enum RemoteCommentAction: String, CaseIterable, Identifiable, Sendable {
  case markAddressed
  case dismiss
  case reopen
  case withdraw

  public var id: String { rawValue }

  public var status: RemoteCommentStatus {
    switch self {
    case .markAddressed: .addressed
    case .dismiss, .withdraw: .dismissed
    case .reopen: .open
    }
  }

  public static func available(_ thread: RemoteCommentThread, mayModerate: Bool) -> [RemoteCommentAction] {
    let status = thread.status ?? .open
    if mayModerate { return status == .open ? [.markAddressed, .dismiss] : [.reopen] }
    return thread.mine && status == .open ? [.withdraw] : []
  }
}

public struct RemoteCommentSections: Equatable, Sendable {
  public let passages: [RemoteCommentThread]
  public let document: [RemoteCommentThread]

  public var isEmpty: Bool { passages.isEmpty && document.isEmpty }

  public static func grouped(
    _ threads: [RemoteCommentThread], showing status: RemoteCommentStatus
  ) -> RemoteCommentSections {
    let shown = threads.filter { ($0.status ?? .open) == status }
    return RemoteCommentSections(
      passages: shown.filter(\.isPassage), document: shown.filter { !$0.isPassage })
  }
}

public enum RemoteCommentReveal: Equatable, Sendable {
  case list
  case thread(RemoteCommentThread)
  case onPage(String?)
  case missing

  public static func homePage(_ pageID: String?) -> Bool { pageID == nil || pageID == "home" }

  public static func find(
    _ link: ArtifactCommentLink, shown: [RemoteCommentThread], everywhere: [RemoteCommentThread]?,
    currentPage: String?, knownPages: [String]
  ) -> RemoteCommentReveal {
    if link == .list { return .list }
    if let thread = match(link, in: shown) { return .thread(thread) }
    guard let everywhere, let thread = match(link, in: everywhere) else { return .missing }
    let page = homePage(thread.pageID) ? nil : thread.pageID
    guard page != currentPage, page == nil || knownPages.contains(page ?? "") else { return .missing }
    return .onPage(page)
  }

  public static func match(_ link: ArtifactCommentLink, in threads: [RemoteCommentThread]) -> RemoteCommentThread? {
    switch link {
    case .list: nil
    case .thread(let id): threads.first { $0.id == id }
    case .reply(let id): threads.first { $0.replies.contains { $0.id == id } }
    }
  }
}
