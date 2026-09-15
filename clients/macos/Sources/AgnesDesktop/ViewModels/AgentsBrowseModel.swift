import Foundation

/// The Agents page (spec 3.4). Read-only by construction: "the desktop never
/// performs an agent mutation itself in v1", so every control this model
/// exposes either opens a conversation (`ChatModel.openNew(agentSlug:)`) or
/// opens the web builder (`WebLinkOpener`, spec 2.6/3.7).
@MainActor
public final class AgentsBrowseModel: ObservableObject {
  /// What a card's trailing control renders, derived purely from
  /// `AgentCard.ownership` + `.management` (never mutated by this model).
  public enum TrailingControl: Equatable {
    case defaultLock(String)
    case sharedLabel(String)
    case manageInBrowser(path: String)
    case none
  }

  @Published public private(set) var ready: [AgentCard] = []
  @Published public private(set) var drafts: [AgentCard] = []
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var needsCLIUpdate = false
  @Published public private(set) var isLoading = false

  /// Fired when a typed authentication error came back, so `AccountModel`
  /// can move every screen to the signed-out state (spec 3.8).
  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  public var isEmpty: Bool { ready.isEmpty && drafts.isEmpty }

  private let cli: any AgnesCLIProviding
  /// The pattern used by `LibraryBrowseModel.refresh`: each call claims the
  /// next sequence number, and a result is applied only if it is still the
  /// latest one requested — a superseded refresh's answer is discarded
  /// instead of racing the newer one for the last write.
  private var latestRefreshSequence = 0

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  public func refresh(executable: URL) async {
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    isLoading = true
    defer { if sequence == latestRefreshSequence { isLoading = false } }
    do {
      let cards = try await cli.agentCards(executable: executable)
      guard sequence == latestRefreshSequence else { return }
      ready = cards.filter { $0.status == .ready }
      // Spec principle 6: a status this build does not recognise is never
      // coerced into a known case — it lands in Drafts, rendered with its
      // own `statusLabel`, rather than dropped or mislabeled Ready.
      drafts = cards.filter { $0.status != .ready }
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      guard sequence == latestRefreshSequence else { return }
      apply(error)
    }
  }

  public func invalidate() {
    ready = []
    drafts = []
    errorMessage = nil
    needsCLIUpdate = false
  }

  /// Derived from `ownership`/`management`: `default` and `shared` each
  /// render their own fixed, terminal control (spec 3.4) — the default
  /// agent can never be edited or deleted by anyone, and a shared agent
  /// names its owner rather than offering edit, regardless of what
  /// `management` reports for either. A `mine` agent (the only other kind)
  /// falls through to whatever browser edit action the server actually
  /// granted.
  public static func trailingControl(for card: AgentCard) -> TrailingControl {
    switch card.ownership.kind {
    case "default":
      return .defaultLock(Vocabulary.agentsDefault)
    case "shared":
      if let owner = card.ownership.ownerName {
        return .sharedLabel(Vocabulary.agentsOwnedBy(name: owner))
      }
      return .sharedLabel(Vocabulary.agentsSharedWithYou)
    default:
      guard card.management.edit.opensInBrowser, let path = card.management.edit.path else {
        return .none
      }
      return .manageInBrowser(path: path)
    }
  }

  /// Delete is offered only as a browser jump, and never for a `default` or
  /// `shared` agent — mirroring `trailingControl`'s ownership-first rule.
  public static func deleteControl(for card: AgentCard) -> String? {
    guard card.ownership.kind != "default", card.ownership.kind != "shared" else { return nil }
    guard card.management.delete.opensInBrowser, let path = card.management.delete.path else {
      return nil
    }
    return path
  }

  private func apply(_ error: Error) {
    if (error as? AgnesCLIError)?.isCommandUnavailable == true {
      needsCLIUpdate = true
      errorMessage = Vocabulary.desktopUpdateCLI
      return
    }
    needsCLIUpdate = false
    errorMessage = error.localizedDescription
    if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
      onAuthenticationFailure?(error)
    }
  }
}
