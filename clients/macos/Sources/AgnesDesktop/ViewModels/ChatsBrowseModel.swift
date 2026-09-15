import Foundation

/// The "View all chats" page (spec 3.5): the same rows the rail shows, in a
/// full list, with the archived filter and the row actions
/// Pin/Unpin/Rename/Archive/Unarchive/Delete — every one of them a single
/// `agnes chat sessions <verb> --json` call whose returned row replaces the
/// local one (spec 5.3: "each `--json` returning the updated row"). The
/// server owns the order; this model never re-sorts what it gets back.
@MainActor
public final class ChatsBrowseModel: ObservableObject {
  @Published public private(set) var rows: [ConversationRow] = []
  @Published public var showsArchived = false
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var needsCLIUpdate = false
  @Published public private(set) var isLoading = false
  @Published public private(set) var isMutating = false

  /// Fired after a delete (soft or permanent) so Task 8 can reconcile the
  /// currently open conversation if it was the one deleted.
  public var onConversationDeleted: (@MainActor (String) -> Void)?
  /// Fired after a rename so Task 8 can update the currently open
  /// conversation's displayed title without waiting for its own refresh.
  public var onConversationRenamed: (@MainActor (ConversationRow) -> Void)?
  /// Fired when a typed authentication error came back, so `AccountModel`
  /// can move every screen to the signed-out state (spec 3.8).
  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  /// `AgnesCLIProviding.listChatSessions` does not yet surface the server's
  /// `next_cursor` to its caller (see that method's own doc comment) — this
  /// is a display cap on one page, the same convention `LibraryBrowseModel`
  /// and `AgentsBrowseModel` already use, not a "load more" feature.
  public static let pageSize = 200

  private let cli: any AgnesCLIProviding
  /// Same pattern as `AgentsBrowseModel`/`LibraryBrowseModel`: each `refresh`
  /// claims the next sequence number, and a result is applied only if it is
  /// still the latest one requested — a superseded refresh's answer is
  /// discarded instead of racing the newer one for the last write, and
  /// `invalidate()` bumps it too so an in-flight call from before a
  /// workspace switch can never land under the new one.
  private var latestRefreshSequence = 0

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  /// Spec 3.5: "Delete permanently" only from the archived view.
  public static func canDeletePermanently(_ row: ConversationRow) -> Bool {
    row.archived == true
  }

  public func refresh(executable: URL) async {
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    let requestedShowsArchived = showsArchived
    let scope: ChatSessionScope = requestedShowsArchived ? .archived : .active
    isLoading = true
    defer { if sequence == latestRefreshSequence { isLoading = false } }
    do {
      let fetched = try await cli.listChatSessions(
        executable: executable, scope: scope, limit: Self.pageSize, cursor: nil)
      guard sequence == latestRefreshSequence else { return }
      // Belt-and-suspenders on top of the server's own `--archived`/`--all`
      // filter: a row that does not actually match the requested filter
      // (an older CLI that ignored the flag, say) is never shown as if it
      // did.
      rows = fetched.filter { ($0.archived == true) == requestedShowsArchived }
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      guard sequence == latestRefreshSequence else { return }
      apply(error)
    }
  }

  public func setPinned(_ row: ConversationRow, on pinned: Bool, executable: URL) async {
    await mutate {
      try await self.cli.pinConversation(
        executable: executable, conversationID: row.id, pinned: pinned)
    }
  }

  public func rename(_ row: ConversationRow, to title: String, executable: URL) async {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return }
    await mutate {
      let updated = try await self.cli.renameConversation(
        executable: executable, conversationID: row.id, title: trimmed)
      self.onConversationRenamed?(updated)
      return updated
    }
  }

  public func setArchived(_ row: ConversationRow, on archived: Bool, executable: URL) async {
    await mutate {
      try await self.cli.setConversationArchived(
        executable: executable, conversationID: row.id, archived: archived)
    }
    // A row that just left this view's filter (unarchiving while viewing
    // Archived, or archiving while viewing the active list) leaves the list
    // too, without waiting for a full re-fetch.
    rows.removeAll { $0.id == row.id && ($0.archived == true) != showsArchived }
  }

  /// A permanent delete is only ever issued for a row `canDeletePermanently`
  /// (an archived row); any other request for `permanent: true` is silently
  /// refused rather than forwarded to the CLI — the view is expected to gate
  /// its own control the same way, so reaching this guard at all means the
  /// view and the model have disagreed, and refusing is the safe default.
  public func delete(_ row: ConversationRow, permanent: Bool, executable: URL) async {
    guard !permanent || Self.canDeletePermanently(row) else { return }
    guard !isMutating else { return }
    isMutating = true
    defer { isMutating = false }
    do {
      try await cli.deleteConversation(
        executable: executable, conversationID: row.id, permanent: permanent)
      rows.removeAll { $0.id == row.id }
      onConversationDeleted?(row.id)
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      apply(error)
    }
  }

  public func invalidate() {
    latestRefreshSequence += 1
    rows = []
    errorMessage = nil
    needsCLIUpdate = false
  }

  private func mutate(_ body: @escaping () async throws -> ConversationRow) async {
    guard !isMutating else { return }
    isMutating = true
    defer { isMutating = false }
    do {
      let updated = try await body()
      if let index = rows.firstIndex(where: { $0.id == updated.id }) {
        rows[index] = updated
      }
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      apply(error)
    }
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
