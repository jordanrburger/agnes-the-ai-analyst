import AgnesCore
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

  private struct LoadKey: Equatable {
    let epoch: Int
    let executable: URL
  }

  private let loads = OwnedLoad<LoadKey>()
  private var workspaceEpoch = 0

  public var lastLoadedAt: Date? { loads.lastCompletedAt }

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  /// Library and Chats both gained real cursor-based "Load more" paging
  /// (`LibraryBrowseModel.loadMore`, `ChatsBrowseModel.loadMore`) — Agents
  /// deliberately did not. The real `agent list --json`
  /// (`cli/commands/agent.py:188-196`, verified read-only on
  /// `pd-desktop-web-ia-parity`) takes no `--limit`/`--cursor` and returns
  /// no `next_cursor`; it always fetches the caller's entire agent roster
  /// in one call. There is no page to load more of.
  public func refresh(executable: URL) async {
    await loads.run(loadKey(executable), mode: .replace) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func ensureLoaded(executable: URL) async {
    await loads.run(
      loadKey(executable), mode: .ensure(maxAge: RefreshCoordinator.visibleRefreshInterval)
    ) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func refreshSharingInFlight(executable: URL) async {
    await loads.run(loadKey(executable), mode: .share) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  private func loadKey(_ executable: URL) -> LoadKey {
    LoadKey(epoch: workspaceEpoch, executable: executable)
  }

  private func performRefresh(
    executable: URL, isCurrent: @escaping @MainActor () -> Bool
  ) async -> Bool {
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    isLoading = true
    defer { if sequence == latestRefreshSequence { isLoading = false } }
    do {
      let cards = try await cli.agentCards(executable: executable)
      guard sequence == latestRefreshSequence, isCurrent() else { return false }
      ready = cards.filter { $0.status == .ready }
      // Spec principle 6: a status this build does not recognise is never
      // coerced into a known case — it lands in Drafts, rendered with its
      // own `statusLabel`, rather than dropped or mislabeled Ready.
      drafts = cards.filter { $0.status != .ready }
      errorMessage = nil
      needsCLIUpdate = false
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard sequence == latestRefreshSequence, isCurrent() else { return false }
      apply(error)
      return false
    }
  }

  /// `refresh`'s in-flight guard alone does not protect a workspace switch
  /// — bumping the sequence here means a result from the OLD workspace's
  /// still-in-flight call, landing after this `invalidate()`, is discarded
  /// as superseded rather than published under the new workspace (spec 3.9:
  /// "a CLI configuration switch can never mix workspaces").
  public func cancelLoads() {
    loads.cancel()
  }

  public func invalidate() {
    cancelLoads()
    workspaceEpoch += 1
    latestRefreshSequence += 1
    isLoading = false
    ready = []
    drafts = []
    errorMessage = nil
    needsCLIUpdate = false
  }

  /// Derived from `ownership`/`management`: `default` and `shared` each
  /// render their own fixed, terminal control (spec 3.4) — the default
  /// agent can never be edited or deleted by anyone, and a shared agent
  /// names its owner rather than offering edit, regardless of what
  /// `management` reports for either. `mine` is the only kind that falls
  /// through to a browser edit action — anything else, including an
  /// unrecognised or missing kind (`AgentOwnership.unknownKind`), renders
  /// nothing rather than guessing ownership from `management` alone.
  ///
  /// `management.*.reason` is decoded (`AgentManagementAction. reason`) but
  /// never read here — every browser-located control explains itself with
  /// the one fixed "Opens in your browser" string regardless of which
  /// reason the server gave. Acceptable for v1 (spec only requires that
  /// string); a future reason worth explaining differently would need this
  /// switch to read it.
  public static func trailingControl(for card: AgentCard) -> TrailingControl {
    switch card.ownership.kind {
    case "default":
      return .defaultLock(Vocabulary.agentsDefault)
    case "shared":
      if let owner = card.ownership.ownerName {
        return .sharedLabel(Vocabulary.agentsOwnedBy(name: owner))
      }
      return .sharedLabel(Vocabulary.agentsSharedWithYou)
    case "mine":
      guard card.management.edit.opensInBrowser, let path = card.management.edit.path else {
        return .none
      }
      return .manageInBrowser(path: path)
    default:
      return .none
    }
  }

  /// Delete is offered only as a browser jump, and only for a `mine` agent
  /// — mirroring `trailingControl`'s positive-case rule.
  public static func deleteControl(for card: AgentCard) -> String? {
    guard card.ownership.kind == "mine" else { return nil }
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
