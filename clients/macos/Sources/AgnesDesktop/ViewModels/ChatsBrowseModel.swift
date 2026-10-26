import AgnesCore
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
  /// True while a `loadMore()` fetch is in flight — distinct from
  /// `isLoading`, the whole-list (re)load spinner.
  @Published public private(set) var isLoadingMore = false
  @Published public private(set) var nextCursor: String?

  /// Fired after a delete (soft or permanent) so Task 8 can reconcile the
  /// currently open conversation if it was the one deleted.
  public var onConversationDeleted: (@MainActor (String) -> Void)?
  /// Fired after a rename so Task 8 can update the currently open
  /// conversation's displayed title without waiting for its own refresh.
  public var onConversationRenamed: (@MainActor (ConversationRow) -> Void)?
  /// The counterpart to `onConversationRenamed` for
  /// `setPinned`/`setArchived` — those two mutations fired nothing at all,
  /// so pinning or archiving from the Chats page updated this page's own
  /// table but left the rail's Pinned/Recent sections (which read
  /// `ChatModel.conversations`) stale for up to 60 s (the next timer
  /// tick). Fired with the server's updated row, same as rename.
  public var onConversationPinnedOrArchived: (@MainActor (ConversationRow) -> Void)?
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
  /// Which `loadMore()` owns `isLoadingMore`. A refresh supersedes an
  /// in-flight page fetch; it hands the flag back at once (bumping this),
  /// and the superseded fetch, no longer the owner, leaves it alone —
  /// before, it never cleared the flag at all, and Load more stayed
  /// disabled until the app restarted.
  private var loadMoreOwner = 0
  /// Library's workspace-change guard, applied to Chats: bumped by `invalidate()`. A pin,
  /// rename, archive or delete stamps it before its CLI call and, once it
  /// moved, applies nothing — no row splice, no rail callback, no follow-up
  /// call, no error — and no longer holds `isMutating`.
  private var workspaceEpoch = 0

  private struct LoadKey: Equatable {
    let epoch: Int
    let executable: URL
    let showsArchived: Bool
  }

  private let loads = OwnedLoad<LoadKey>()

  public var lastLoadedAt: Date? { loads.lastCompletedAt }

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  /// Spec 3.5: "Delete permanently" only from the archived view.
  public static func canDeletePermanently(_ row: ConversationRow) -> Bool {
    row.archived == true
  }

  /// The web withholds Pin *and* Unpin on an archived row in either
  /// direction (`chat_row_menu.js:218-221`: "No pin item on an archived
  /// row, in either direction") — an archived row is a state the web
  /// treats as "cannot be pinned", not merely "not currently pinned".
  public static func canPin(_ row: ConversationRow) -> Bool {
    row.archived != true
  }

  /// The agent name for a row's `agentID`, resolved against the roster the
  /// desktop already fetches (`AgnesCLIProviding.listAgents` /
  /// `ChatModel.agents`) — the closest local equivalent to the web's
  /// server-computed `agent_label` (`app/web/router.py:12709`), which
  /// `agnes chat sessions --json` does not carry yet (the wire gap is
  /// raised cross-plan for server Task 5 to add `agent_label` to that
  /// row). `nil` `agentID` matches the web's own default ("Default agent"
  /// for a session with no agent); an id the roster does not recognise
  /// renders as the raw id rather than guessing.
  public static func agentLabel(
    for row: ConversationRow, agents: [AgentRow], brand: String = Vocabulary.brandDefaultName
  ) -> String {
    guard let agentID = row.agentID else { return Vocabulary.chatsDefaultAgent(brandShort: brand) }
    return agents.first { $0.id == agentID }?.name ?? agentID
  }

  /// Real paging, wired end to end —
  /// `AgnesCLIOutputParser.parseChatSessionsPage` now surfaces the
  /// server's own `next_cursor`, so this reflects what the server actually
  /// said rather than a `rows.count == pageSize` guess. `nil` once the
  /// last page has been fetched, or before the first `refresh()`.
  public var hasMoreRows: Bool { nextCursor != nil }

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
    LoadKey(epoch: workspaceEpoch, executable: executable, showsArchived: showsArchived)
  }

  private func performRefresh(
    executable: URL, isCurrent: @escaping @MainActor () -> Bool
  ) async -> Bool {
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    releaseLoadMore()
    let requestedShowsArchived = showsArchived
    let scope: ChatSessionScope = requestedShowsArchived ? .archived : .active
    isLoading = true
    defer { if sequence == latestRefreshSequence { isLoading = false } }
    do {
      let page = try await cli.listChatSessionsPage(
        executable: executable, scope: scope, limit: Self.pageSize, cursor: nil)
      guard sequence == latestRefreshSequence, isCurrent() else { return false }
      // Belt-and-suspenders on top of the server's own `--archived`/`--all`
      // filter: a row that does not actually match the requested filter
      // (an older CLI that ignored the flag, say) is never shown as if it
      // did.
      rows = page.rows.filter { ($0.archived == true) == requestedShowsArchived }
      nextCursor = page.nextCursor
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

  /// Fetches the next page (`--cursor <next_cursor>`) and appends it to
  /// `rows` — a `refresh()` (toggling the archived filter, or any other
  /// reload) is what starts over from page one. A superseded fetch (the
  /// filter changed while this was in flight) is discarded, same
  /// discipline as `refresh()`.
  public func loadMore(executable: URL) async {
    guard let cursor = nextCursor, !isLoadingMore, !isLoading else { return }
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    let requestedShowsArchived = showsArchived
    let scope: ChatSessionScope = requestedShowsArchived ? .archived : .active
    loadMoreOwner += 1
    let owner = loadMoreOwner
    isLoadingMore = true
    defer { if owner == loadMoreOwner { isLoadingMore = false } }
    do {
      let page = try await cli.listChatSessionsPage(
        executable: executable, scope: scope, limit: Self.pageSize, cursor: cursor)
      guard sequence == latestRefreshSequence else { return }
      let newRows = page.rows.filter { ($0.archived == true) == requestedShowsArchived }
      rows += newRows
      nextCursor = page.nextCursor
    } catch is CancellationError {
      return
    } catch {
      guard sequence == latestRefreshSequence else { return }
      apply(error)
    }
  }

  /// Silently refuses on an archived row, same belt-and-suspenders shape
  /// as `delete`'s `permanent` gate — the view is expected to hide the
  /// control the same way, so reaching this guard at all means the two
  /// have disagreed.
  public func setPinned(_ row: ConversationRow, on pinned: Bool, executable: URL) async {
    guard Self.canPin(row) else { return }
    // Callbacks fire only after `mutate` confirmed the answer still belongs
    // to this workspace (it returns `nil` otherwise).
    guard
      let updated = await mutate({
        try await self.cli.pinConversation(
          executable: executable, conversationID: row.id, pinned: pinned)
      })
    else { return }
    onConversationPinnedOrArchived?(updated)
  }

  public func rename(_ row: ConversationRow, to title: String, executable: URL) async {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    // Mirrors `chats_page.js:205`'s `title === current` short-circuit —
    // an unchanged title is a no-op, not a CLI round-trip and an
    // `onConversationRenamed` fire for nothing.
    guard !trimmed.isEmpty, trimmed != (row.title ?? "") else { return }
    guard
      let updated = await mutate({
        try await self.cli.renameConversation(
          executable: executable, conversationID: row.id, title: trimmed)
      })
    else { return }
    onConversationRenamed?(updated)
  }

  public func setArchived(_ row: ConversationRow, on archived: Bool, executable: URL) async {
    // `mutate`'s return tells us whether the archive call actually
    // succeeded (and still belongs to this workspace) — a failed call must
    // never fall through to the local unpin or the local-removal line below.
    guard
      let answer = await mutate({
        try await self.cli.setConversationArchived(
          executable: executable, conversationID: row.id, archived: archived)
      })
    else { return }
    // The server clears the pin in the same statement that archives
    // (`app/chat/persistence.py::archive_session` and
    // `src/repositories/chat_sessions_pg.py`: `SET archived = TRUE,
    // pinned_at = NULL`), but answers only `{"id", "archived"}`. A
    // successful archive is therefore also an unpin: recorded locally here
    // rather than with a second call whose failure would report a
    // completed archive as failed.
    var updated = answer
    if archived {
      updated.pinned = false
      if let index = rows.firstIndex(where: { $0.id == row.id }) {
        rows[index] = rows[index].merging(updated)
      }
    }
    onConversationPinnedOrArchived?(updated)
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
    let epoch = workspaceEpoch
    isMutating = true
    defer { if epoch == workspaceEpoch { isMutating = false } }
    do {
      try await cli.deleteConversation(
        executable: executable, conversationID: row.id, permanent: permanent)
      guard epoch == workspaceEpoch else { return }
      rows.removeAll { $0.id == row.id }
      loads.markStale()
      onConversationDeleted?(row.id)
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  private func releaseLoadMore() {
    loadMoreOwner += 1
    isLoadingMore = false
  }

  public func cancelLoads() {
    loads.cancel()
  }

  public func invalidate() {
    cancelLoads()
    latestRefreshSequence += 1
    isLoading = false
    workspaceEpoch += 1
    // The previous workspace's in-flight mutation no longer owns the lock.
    isMutating = false
    releaseLoadMore()
    rows = []
    nextCursor = nil
    errorMessage = nil
    needsCLIUpdate = false
  }

  /// Returns the server's updated row on success, `nil` on failure (a typed
  /// error is recorded via `apply(_:)`, or `isMutating` was already true) —
  /// callers that need to know whether the mutation actually happened
  /// (`setArchived`'s local unpin and its local-removal line) branch on
  /// this instead of re-deriving success from `rows`' own state.
  @discardableResult
  private func mutate(_ body: @escaping () async throws -> ConversationRow) async -> ConversationRow? {
    guard !isMutating else { return nil }
    let epoch = workspaceEpoch
    isMutating = true
    defer { if epoch == workspaceEpoch { isMutating = false } }
    do {
      let updated = try await body()
      // A previous workspace's answer: dropped, and `nil` tells the caller
      // to skip its callbacks and follow-ups too.
      guard epoch == workspaceEpoch else { return nil }
      // The real mutation routes return only the fields they changed
      // (`{"id","pinned"}` / `{"id","archived"}` / `{"id","title"}` —
      // `app/api/chat.py:415/473/654`, verified read-only) — the same
      // minimal-answer trap `RefreshCoordinator`'s rail splicing already
      // guards against with `ConversationRow. merging(_:)`. Replacing the
      // row outright here blanked this table's own Title/Agent/Last
      // message/Messages columns for the row just mutated, until the next
      // full refresh.
      if let index = rows.firstIndex(where: { $0.id == updated.id }) {
        rows[index] = rows[index].merging(updated)
      }
      loads.markStale()
      errorMessage = nil
      needsCLIUpdate = false
      return updated
    } catch {
      guard epoch == workspaceEpoch else { return nil }
      apply(error)
      return nil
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
