import AgnesCore
import Foundation

extension ChatModel {
  // MARK: - Discovery

  /// Refreshed on screen entry, after every `CLI_EXIT`, and on demand.
  ///
  /// Stamped with `directoryEpoch`, not `connectionGeneration` —
  /// `conversations` is retained, process-independent state, so a conversation
  /// switch must not discard a listing that was already in flight. A listing
  /// whose epoch moved while it was in flight is re-issued exactly once
  /// against the post-transition world; the result is then merged by id rather
  /// than replacing the array wholesale, so a row `adopt()` (or the
  /// `FATAL`/`CLI_EXIT` paths) inserted locally survives a server listing that
  /// has not caught up to it yet.
  public func refreshConversations() async {
    await trackDirectoryListing { await self.listConversations() }
  }

  /// Same epoch/merge rationale as `refreshConversations()`.
  public func refreshAgents() async {
    await trackDirectoryListing { await self.listAgentRows() }
  }

  /// Called by `TerminationCoordinator` after `beginTerminating()`: cancels
  /// every in-flight listing (the CLI client turns that into a signal to the
  /// child) and waits for each to return. `isTerminating` is already latched,
  /// so nothing can register a new listing or retry an old one meanwhile.
  /// Bounded by the child's own SIGINT-to-SIGKILL escalation
  /// (`AgentRunShutdownEnvelope`) and, above that, by the coordinator's
  /// deadline.
  func cancelDirectoryListingsForTermination() async {
    let listings = Array(directoryListings.values)
    for listing in listings { listing.cancel() }
    for listing in listings { await listing.value }
  }

  /// Runs one listing as a tracked task. A listing refused mid-shutdown must
  /// never spawn a child that can outlive `TerminationCoordinator`'s
  /// `reply(true)`. The caller's own cancellation (a view going away) is
  /// forwarded to the tracked task.
  private func trackDirectoryListing(_ body: @escaping @MainActor () async -> Void) async {
    guard !isTerminating else { return }
    let id = UUID()
    let listing = Task { await body() }
    directoryListings[id] = listing
    await withTaskCancellationHandler {
      await listing.value
    } onCancel: {
      listing.cancel()
    }
    directoryListings[id] = nil
  }

  /// True when a listing must stop: termination began or its task was
  /// cancelled. Checked before every attempt, so the epoch retry can never
  /// spawn a second child on the way out.
  private var directoryListingMustStop: Bool {
    isTerminating || Task.isCancelled
  }

  /// A listing whose directory epoch moved while it ran is retried against
  /// the new world; every attempt — the retry included — is checked before
  /// it publishes, and one that is overtaken on its last attempt publishes
  /// nothing (no rows, no error), leaving the directory to its own refresh.
  static let directoryListingAttempts = 2

  private func listConversations() async {
    guard case .success(let executable) = executableLocator() else { return }
    for _ in 0..<Self.directoryListingAttempts {
      guard !directoryListingMustStop else { return }
      let epoch = directoryEpoch
      do {
        let rows = try await cli.listChatSessions(
          executable: executable, scope: .active, limit: nil, cursor: nil)
        guard epoch == directoryEpoch else { continue }
        conversations = Self.mergedByID(
          existing: conversations, fresh: rows, keeping: pendingConversationIDs)
        pendingConversationIDs.subtract(rows.map(\.id))
        conversationsError = nil
        lastRefreshSucceeded = true
        hasListedConversations = true
        return
      } catch {
        // A listing cancelled on the way out is not an error to show.
        guard !directoryListingMustStop else { return }
        guard epoch == directoryEpoch else { continue }
        // Keep the last good rows; the list is a convenience, not the session.
        conversationsError = error.localizedDescription
        lastRefreshSucceeded = false
        return
      }
    }
  }

  /// A fresh, UNMERGED `chat sessions --all` listing, used ONLY to reconcile
  /// the currently open conversation (`reconcileSelectedConversation(with:)`).
  /// Unlike `refreshConversations()` — which merges into the retained
  /// `conversations` array so a listing lagging the rail never drops a locally
  /// known row — this must return the server's rows exactly as given: an id
  /// absent here is proof the server does not have it (deleted), not merely
  /// "this particular listing hasn't caught up". `--all` (rather than
  /// `--active`) is what lets an archived row be told apart from a deleted one
  /// at all — both are absent from `--active`.
  ///
  /// Absence only proves deletion against EVERY session, and the server
  /// answers one page (50 rows by default), so this follows `next_cursor`
  /// to the end at the server's largest page size. Returns `nil` — never a
  /// partial list — when any page fails, the workspace changes, quitting
  /// begins, or the page ceiling is reached, so a caller never reconciles
  /// against an incomplete fetch.
  public func fetchAllConversationsForReconciliation(executable: URL) async -> [ConversationRow]? {
    let epoch = workspaceEpoch
    var rows: [ConversationRow] = []
    var cursor: String?
    for _ in 0..<Self.reconciliationPageCeiling {
      guard !isTerminating, epoch == workspaceEpoch else { return nil }
      guard
        let page = try? await cli.listChatSessionsPage(
          executable: executable, scope: .all, limit: Self.reconciliationPageSize, cursor: cursor),
        epoch == workspaceEpoch
      else { return nil }
      rows += page.rows
      guard let next = page.nextCursor else { return rows }
      cursor = next
    }
    return nil
  }

  /// The server's largest `chat sessions` page (`SESSIONS_MAX_PAGE_SIZE`).
  static let reconciliationPageSize = 200
  /// Pages followed before giving up without reconciling (40 000 sessions).
  static let reconciliationPageCeiling = 200

  /// Same attempt and publish rule as `listConversations()`.
  private func listAgentRows() async {
    guard case .success(let executable) = executableLocator() else { return }
    for _ in 0..<Self.directoryListingAttempts {
      guard !directoryListingMustStop else { return }
      let epoch = directoryEpoch
      do {
        let rows = try await cli.listAgents(executable: executable)
        guard epoch == directoryEpoch else { continue }
        // No agent row is ever created locally, so the listing is the list.
        agents = rows
        agentsError = nil
        return
      } catch {
        guard !directoryListingMustStop else { return }
        guard epoch == directoryEpoch else { continue }
        agentsError = error.localizedDescription
        return
      }
    }
  }

  /// The composer's agent selector (Task 7, spec 3.2/3.7): `AgentCard`
  /// carries `ownership`, unlike the picker's plain `AgentRow` list.
  ///
  /// Stamped with `workspaceEpoch` — a roster fetched for the previous
  /// workspace is dropped, never shown in the next one.
  /// `RefreshCoordinator` reloads it on every full sweep, since
  /// `invalidateWorkspace()` empties it and the composer's own `.task` only
  /// runs when the composer first appears.
  public func refreshAgentCards() async {
    guard !isTerminating else { return }
    await agentCardsLoad.run(workspaceEpoch, mode: .share) { isCurrent in
      await self.loadAgentCards(isCurrent: isCurrent)
    }
  }

  private func loadAgentCards(isCurrent: @escaping @MainActor () -> Bool) async -> Bool {
    guard case .success(let executable) = executableLocator() else { return false }
    let epoch = workspaceEpoch
    do {
      let cards = try await cli.agentCards(executable: executable)
      guard epoch == workspaceEpoch, isCurrent() else { return false }
      agentCards = cards
      agentCardsError = nil
      agentCardsLoaded = true
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard epoch == workspaceEpoch, isCurrent() else { return false }
      agentCardsError = error.localizedDescription
      return false
    }
  }

  /// Server rows keep the server's order and replace every earlier server
  /// row, so one the server stopped listing (archived, deleted) disappears.
  /// Only a row in `pendingIDs` — inserted locally and not yet seen in any
  /// listing — is appended after them rather than dropped.
  static func mergedByID<T: Identifiable>(
    existing: [T], fresh: [T], keeping pendingIDs: Set<T.ID>
  ) -> [T] {
    let freshIDs = Set(fresh.map(\.id))
    return fresh + existing.filter { pendingIDs.contains($0.id) && !freshIDs.contains($0.id) }
  }

  /// `SESSION.agent_slug` is null on resume; the agent comes from `agent_id`.
  public var agentForCurrentConversation: AgentRow? {
    if let slug = sessionInfo?.agentSlug, let match = agents.first(where: { $0.slug == slug }) {
      return match
    }
    guard let agentID = sessionInfo?.agentID else { return nil }
    return agents.first { $0.id == agentID }
  }

  // MARK: - History

  public func refreshHistory() async {
    guard let controller else {
      appendActivity("History refresh not sent: no active connection.", raw: nil, key: conversationKey)
      return
    }
    // Shares `send()`'s connection-liveness gate — a history request must
    // not be admitted mid-startup, mid-shutdown, or after `FATAL`.
    // `executionMayContinue` is deliberately not part of
    // `canIssueCommand`: "Refresh history" is one of the uncertainty
    // banner's own recovery actions and must keep working while it is set.
    guard canIssueCommand else {
      appendActivity(
        "History refresh not sent: the connection is not ready to accept commands.",
        raw: nil, key: conversationKey)
      return
    }
    guard pending.history == nil else { return }
    let opID = nextOpID()
    let key = conversationKey
    pending.history = opID
    do {
      try await controller.send(.history(opID: opID))
    } catch {
      pending.history = nil
      appendActivity(
        "History refresh could not be sent: \(error.localizedDescription)", raw: nil, key: key)
    }
  }

  @discardableResult
  func applyHistoryResult(_ result: JSONValue, key: String) -> Bool {
    guard let info = ChatRecordDecoder.decodeHistoryResult(result) else { return false }
    // `decodeHistoryResult` happily decodes a `result` object with no
    // `messages` field at all into `messages: []`, which would otherwise
    // wipe every persisted row and the truncation marker.
    guard result["messages"]?.arrayValue != nil else {
      appendActivity("History result carried no messages.", raw: result, key: key)
      return false
    }
    // `decodeSession` defaults a missing/null `state` to `"active"`, so
    // applying `info.isArchived` unconditionally would clear a legitimate
    // read-only flag whenever the CLI sends `"state": null`. Apply it only
    // when the field is actually present — the presence check, not the value,
    // is what makes this correct.
    if result["state"]?.stringValue != nil {
      mutate(key) { $0.isReadOnly = info.isArchived }
    }
    if info.hasMore != nil, state(for: key).hasLoadedEarlier {
      applyLatestPage(info.messages, key: key)
    } else {
      applyHistory(info.messages, historyTruncated: info.historyTruncated, key: key)
      if info.hasMore != nil {
        mutate(key) { $0.earlierCursor = info.before }
      }
    }
    if let seq = info.agentPostSeq {
      mutate(key) { $0.agentPostSeq = seq }
    }
    noteSnapshot()
    evaluateReadAck()
    return true
  }

  /// Persisted messages replace persisted items; local items that never got
  /// marked persisted (`TranscriptReducer.finishTurn`, on a clean `TURN_END`)
  /// stay in the transcript, flagged unconfirmed, never deduplicated by text
  /// — two identical questions are two questions.
  ///
  /// The surviving remainder keeps every item's original relative order — an
  /// activity row (a tool call, a refusal, an "abandoned" notice)
  /// interleaved with a still-local user/agent item must stay interleaved
  /// with it, not hoisted in front of every local item.
  func applyHistory(_ messages: [ChatHistoryMessage], historyTruncated: Bool, key: String) {
    mutate(key) { state in
      state.historyTruncated = historyTruncated
      let remainder = state.items.filter { !$0.isPersisted }.map { item -> TranscriptItem in
        guard item.kind != .activity, item.kind != .card else { return item }
        var copy = item
        copy.isUnconfirmed = true
        return copy
      }
      state.items = messages.map(TranscriptItem.init(historyMessage:)) + remainder
    }
  }

  /// Test seam for the reconciliation rule.
  func applyHistoryForTesting(
    _ messages: [ChatHistoryMessage], historyTruncated: Bool, key: String
  ) {
    applyHistory(messages, historyTruncated: historyTruncated, key: key)
  }

  // MARK: - Uploads

  public func upload(url: URL, kind: ChatUploadKind, asTable: String?) async {
    guard let controller else {
      appendActivity("Upload not sent: no active connection.", raw: nil, key: conversationKey)
      return
    }
    // Without this, an upload could be admitted mid-startup (`self.controller`
    // is assigned before `SESSION` arrives), during `disconnect()`'s shutdown
    // window, or after `FATAL` — the last of which is the dangerous case, since
    // `side_effects: possible` means a file can land in the workspace while the
    // UI reports the command as abandoned.
    guard canIssueCommand else {
      appendActivity(
        "Upload not sent: the connection is not ready to accept commands.",
        raw: nil, key: conversationKey)
      return
    }
    // Reserve before suspending, exactly like `send`.
    guard pending.upload == nil, !currentState.isReadOnly else { return }
    let opID = nextOpID()
    let key = conversationKey
    pending.upload = opID
    do {
      try await controller.send(
        .upload(opID: opID, path: url.path, kind: kind.rawValue, asTable: asTable))
    } catch {
      pending.upload = nil
      appendActivity("Upload failed: \(error.localizedDescription)", raw: nil, key: key)
    }
  }

  func applyUploadResult(_ result: JSONValue, opID: String, key: String) {
    let attachment = ChatAttachment(id: opID, result: ChatUploadResult(from: result))
    mutate(key) { state in
      state.attachments.append(attachment)
      // The reference line is inserted, not enforced: the user can edit it.
      let separator = state.draft.isEmpty ? "" : "\n"
      state.draft += separator + attachment.referenceLine
    }
  }

  public func removeAttachment(id: String) {
    mutate(conversationKey) { $0.attachments.removeAll { $0.id == id } }
  }

  // MARK: - Uncertainty

  public var uncertainBannerText: String {
    "The previous request may still be running on the server. Cancel it (best effort), "
      + "start a new conversation, or check on the web and continue."
  }

  /// Best-effort policy, not admission protection: `/cancel` is a no-op before
  /// the sandbox handle exists and does not wait for the runner to stop, so
  /// the banner stays until the user explicitly resolves it. Deliberately
  /// outside `canIssueCommand`'s gate — a control command like cancel is
  /// always allowed, unlike `send()`/`upload()`/`refreshHistory()`.
  public func cancelUncertainTurn() async {
    guard let controller else {
      appendActivity("Cancel not sent: no active connection.", raw: nil, key: conversationKey)
      return
    }
    guard let target = currentState.uncertainOpID, pending.cancel == nil else { return }
    let opID = nextOpID()
    pending.cancel = PendingCancel(opID: opID, target: target)
    do {
      try await controller.send(.cancel(opID: opID, targetOpID: target))
    } catch {
      pending.cancel = nil
      appendActivity(
        "Cancel could not be sent: \(error.localizedDescription)", raw: nil, key: conversationKey)
    }
  }

  /// The one explicit clear. It is a user policy decision and is recorded as one.
  ///
  /// Clearing only this model's flag is not enough: after an uncertain
  /// `TURN_END` the CLI child keeps its own `uncertain_op_id` and refuses
  /// every later `send` with `session_uncertain` — only a delivered `cancel`
  /// clears it there, and "Continue anyway" is precisely the path for when
  /// that did not happen. A fresh child starts without it, so the same
  /// session is resumed on a new child first, and the flags are cleared (and
  /// Send comes back) only once that child is connected. If the restart
  /// fails the banner stays, so the user can retry or start fresh. The draft
  /// lives in the per-conversation state, which a resume keeps.
  public func continueAnyway() async {
    let key = conversationKey
    guard state(for: key).executionMayContinue else { return }
    // A conversation that never reached `SESSION` is still keyed locally
    // (`new:<UUID>`) and has no session a child could hold uncertainty for.
    if !key.isEmpty, !key.hasPrefix("new:") {
      await restartOnFreshChild(conversationID: key)
      guard conversationKey == key, isConnected else {
        appendActivity(
          "Could not reconnect to continue this conversation"
            + (connectionError.map { ": \($0)" } ?? "."),
          raw: nil, key: key)
        return
      }
    }
    mutate(key) { state in
      state.executionMayContinue = false
      state.uncertainOpID = nil
    }
    appendActivity(
      "You checked on the web and continued this conversation.", raw: nil, key: key)
  }

  /// The strictly safe recovery from uncertainty.
  public func startFresh() async {
    guard let agent = agentForCurrentConversation else {
      // Never guess a slug: ask.
      isAgentPickerPresented = true
      return
    }
    await openNew(agentSlug: agent.slug)
  }

  // MARK: - Files, transcript (Task 7, spec 3.2/5.3)

  /// The Files drawer (spec 3.3/5.3). One-shot commands on the pool lane —
  /// the `--jsonl` protocol is unchanged.
  ///
  /// Bound to the conversation AND the connection it was started for — a
  /// listing that lands after a switch (or a reconnect) is dropped rather
  /// than shown as the new conversation's files. The drawer re-runs this
  /// whenever the open conversation changes.
  public func refreshFiles(executable: URL) async {
    guard !isTerminating, let id = sessionInfo?.sessionID else { return }
    let generation = connectionGeneration
    func isCurrent() -> Bool {
      generation == connectionGeneration && sessionInfo?.sessionID == id
    }
    do {
      let page = try await cli.conversationFilesPage(executable: executable, conversationID: id)
      guard isCurrent() else { return }
      sessionFiles = page.files
      sessionFilesConversationID = id
      sessionFilesTruncated = page.truncated
      filesError = nil
    } catch {
      guard isCurrent() else { return }
      filesError = (error as? AgnesCLIError)?.isCommandUnavailable == true
        ? Vocabulary.desktopUpdateCLI : error.localizedDescription
    }
  }

  /// Downloads `file` from the conversation it was listed for, and only
  /// while that conversation is still the open one: a row from a stale
  /// listing must never be fetched as a file of another conversation.
  public func download(file: ConversationFile, to destination: URL, executable: URL) async {
    guard !isTerminating, let id = sessionFilesConversationID, id == sessionInfo?.sessionID,
      sessionFiles.contains(where: { $0.id == file.id })
    else { return }
    let generation = connectionGeneration
    do {
      try await cli.downloadConversationFile(
        executable: executable, conversationID: id, fileID: file.id, to: destination)
      guard generation == connectionGeneration else { return }
      filesError = nil
    } catch {
      guard generation == connectionGeneration else { return }
      filesError = error.localizedDescription
    }
  }

  /// Copy transcript: the whole thread from the CLI, never the capped
  /// in-memory history (spec 3.2).
  ///
  /// Returns `nil` — so nothing reaches the clipboard — when the workspace
  /// changed or another conversation was opened while the CLI ran; an error
  /// from such a stale fetch is dropped too.
  public func copyTranscript(executable: URL) async -> String? {
    guard !isTerminating, !isCopyingTranscript, let id = sessionInfo?.sessionID else { return nil }
    let epoch = workspaceEpoch
    func isCurrent() -> Bool { epoch == workspaceEpoch && sessionInfo?.sessionID == id }
    isCopyingTranscript = true
    defer { if epoch == workspaceEpoch { isCopyingTranscript = false } }
    do {
      let markdown = try await cli.chatTranscriptMarkdown(executable: executable, conversationID: id)
      return isCurrent() ? markdown : nil
    } catch {
      if isCurrent() { filesError = error.localizedDescription }
      return nil
    }
  }
}
