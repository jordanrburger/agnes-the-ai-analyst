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
  /// Deferred wave, B3: true while a `loadMore()` fetch is in flight —
  /// distinct from `isLoading`, the whole-list (re)load spinner.
  @Published public private(set) var isLoadingMore = false
  @Published public private(set) var nextCursor: String?

  /// Fired after a delete (soft or permanent) so Task 8 can reconcile the
  /// currently open conversation if it was the one deleted.
  public var onConversationDeleted: (@MainActor (String) -> Void)?
  /// Fired after a rename so Task 8 can update the currently open
  /// conversation's displayed title without waiting for its own refresh.
  public var onConversationRenamed: (@MainActor (ConversationRow) -> Void)?
  /// Final review, I4: the counterpart to `onConversationRenamed` for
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
  /// External review C4: which `loadMore()` owns `isLoadingMore`. A
  /// refresh supersedes an in-flight page fetch; it hands the flag back at
  /// once (bumping this), and the superseded fetch, no longer the owner,
  /// leaves it alone — before, it never cleared the flag at all, and Load
  /// more stayed disabled until the app restarted.
  private var loadMoreOwner = 0
  /// The Library S3 fix, applied to Chats: bumped by `invalidate()`. A pin,
  /// rename, archive or delete stamps it before its CLI call and, once it
  /// moved, applies nothing — no row splice, no rail callback, no follow-up
  /// call, no error — and no longer holds `isMutating`.
  private var workspaceEpoch = 0

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  /// Spec 3.5: "Delete permanently" only from the archived view.
  public static func canDeletePermanently(_ row: ConversationRow) -> Bool {
    row.archived == true
  }

  /// Fix round 1, Important 4: the web withholds Pin *and* Unpin on an
  /// archived row in either direction (`chat_row_menu.js:218-221`: "No pin
  /// item on an archived row, in either direction") — an archived row is a
  /// state the web treats as "cannot be pinned", not merely "not currently
  /// pinned".
  public static func canPin(_ row: ConversationRow) -> Bool {
    row.archived != true
  }

  /// The agent name for a row's `agentID`, resolved against the roster the
  /// desktop already fetches (`AgnesCLIProviding.listAgents` /
  /// `ChatModel.agents`) — the closest local equivalent to the web's
  /// server-computed `agent_label` (`app/web/router.py:12709`), which
  /// `agnes chat sessions --json` does not carry yet (Task 6 review,
  /// Important 3 — the wire gap is raised cross-plan for server Task 5 to
  /// add `agent_label` to that row). `nil` `agentID` matches the web's own
  /// default ("Default agent" for a session with no agent); an id the
  /// roster does not recognise renders as the raw id rather than guessing.
  public static func agentLabel(for row: ConversationRow, agents: [AgentRow]) -> String {
    guard let agentID = row.agentID else { return Vocabulary.chatsDefaultAgent }
    return agents.first { $0.id == agentID }?.name ?? agentID
  }

  /// Deferred wave, B3: real paging, wired end to end —
  /// `AgnesCLIOutputParser.parseChatSessionsPage` now surfaces the
  /// server's own `next_cursor`, so this reflects what the server
  /// actually said rather than a `rows.count == pageSize` guess. `nil`
  /// once the last page has been fetched, or before the first `refresh()`.
  public var hasMoreRows: Bool { nextCursor != nil }

  public func refresh(executable: URL) async {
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
      guard sequence == latestRefreshSequence else { return }
      // Belt-and-suspenders on top of the server's own `--archived`/`--all`
      // filter: a row that does not actually match the requested filter
      // (an older CLI that ignored the flag, say) is never shown as if it
      // did.
      rows = page.rows.filter { ($0.archived == true) == requestedShowsArchived }
      nextCursor = page.nextCursor
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      guard sequence == latestRefreshSequence else { return }
      apply(error)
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
    } catch {
      guard sequence == latestRefreshSequence else { return }
      apply(error)
    }
  }

  /// Fix round 1, Important 4: silently refuses on an archived row, same
  /// belt-and-suspenders shape as `delete`'s `permanent` gate — the view
  /// is expected to hide the control the same way, so reaching this guard
  /// at all means the two have disagreed.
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
    // Fix round 1, Minor 4: mirrors `chats_page.js:205`'s `title ===
    // current` short-circuit — an unchanged title is a no-op, not a CLI
    // round-trip and an `onConversationRenamed` fire for nothing.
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
    // Fix round 1, Minor 7: `mutate`'s return tells us whether the archive
    // call actually succeeded — a failed call must never fall through to
    // the unpin follow-up or the local-removal line below (both of which
    // used to run unconditionally, "correct by accident of the predicate"
    // per the review, since a failed mutation leaves `rows` unchanged and
    // the removal predicate then just happened not to match).
    guard
      let updated = await mutate({
        try await self.cli.setConversationArchived(
          executable: executable, conversationID: row.id, archived: archived)
      })
    else { return }
    onConversationPinnedOrArchived?(updated)
    // Fix round 1, Important 4: mirrors `chats_page.js:131` — archiving a
    // pinned row unpins it. The server's own answer to the archive call is
    // trusted first (a server that already clears `pinned` on archive
    // needs no follow-up); only a still-`pinned` row after an `archived:
    // true` mutation gets an explicit unpin call, so a server that behaves
    // correctly costs nothing extra.
    let epoch = workspaceEpoch
    if archived, updated.pinned == true,
      let unpinned = await mutate({
        try await self.cli.pinConversation(
          executable: executable, conversationID: row.id, pinned: false)
      })
    {
      onConversationPinnedOrArchived?(unpinned)
    }
    guard epoch == workspaceEpoch else { return }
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

  public func invalidate() {
    latestRefreshSequence += 1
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
  /// (`setArchived`'s unpin follow-up and its local-removal line) branch on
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
      // Residual round, N4: the real mutation routes return only the
      // fields they changed (`{"id","pinned"}` / `{"id","archived"}` /
      // `{"id","title"}` — `app/api/chat.py:415/473/654`, verified
      // read-only) — the same minimal-answer trap `RefreshCoordinator`'s
      // rail splicing already guards against with `ConversationRow.
      // merging(_:)`. Replacing the row outright here blanked this
      // table's own Title/Agent/Last message/Messages columns for the row
      // just mutated, until the next full refresh.
      if let index = rows.firstIndex(where: { $0.id == updated.id }) {
        rows[index] = rows[index].merging(updated)
      }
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
