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
