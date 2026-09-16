import Foundation

extension ChatModel {
  // MARK: - Discovery

  /// Refreshed on screen entry, after every `CLI_EXIT`, and on demand.
  ///
  /// Round 1, Finding 2 (ruling): stamped with `directoryEpoch`, not
  /// `connectionGeneration` — `conversations` is retained, process-independent
  /// state, so a conversation switch must not discard a listing that was
  /// already in flight. A listing whose epoch moved while it was in flight is
  /// re-issued exactly once against the post-transition world; the result is
  /// then merged by id rather than replacing the array wholesale, so a row
  /// `adopt()` (or the `FATAL`/`CLI_EXIT` paths) inserted locally survives a
  /// server listing that has not caught up to it yet.
  public func refreshConversations() async {
    // Final review, finding 3: a listing refused mid-shutdown must never
    // spawn `agnes chat sessions` — that child can outlive
    // `TerminationCoordinator`'s `reply(true)`.
    guard !isTerminating else { return }
    guard case .success(let executable) = executableLocator() else { return }
    var attempt = 0
    while attempt < 2 {
      let epoch = directoryEpoch
      do {
        let rows = try await cli.listChatSessions(
          executable: executable, scope: .active, limit: nil, cursor: nil)
        if epoch != directoryEpoch, attempt == 0 {
          attempt += 1
          continue
        }
        conversations = Self.mergedByID(existing: conversations, fresh: rows)
        conversationsError = nil
        lastRefreshSucceeded = true
        return
      } catch {
        if epoch != directoryEpoch, attempt == 0 {
          attempt += 1
          continue
        }
        // Keep the last good rows; the list is a convenience, not the session.
        conversationsError = error.localizedDescription
        lastRefreshSucceeded = false
        return
      }
    }
  }

  /// Fix round 1, Critical 1: a fresh, UNMERGED `chat sessions --all`
  /// listing, used ONLY to reconcile the currently open conversation
  /// (`reconcileSelectedConversation(with:)`). Unlike `refreshConversations()`
  /// — which merges into the retained `conversations` array so a listing
  /// lagging the rail never drops a locally known row — this must return
  /// the server's rows exactly as given: an id absent here is proof the
  /// server does not have it (deleted), not merely "this particular
  /// listing hasn't caught up". `--all` (rather than `--active`) is what
  /// lets an archived row be told apart from a deleted one at all — both
  /// are absent from `--active`. Returns `nil` on any failure (including
  /// mid-shutdown), so a caller never reconciles against a failed fetch.
  public func fetchAllConversationsForReconciliation(executable: URL) async -> [ConversationRow]? {
    guard !isTerminating else { return nil }
    return try? await cli.listChatSessions(
      executable: executable, scope: .all, limit: nil, cursor: nil)
  }

  /// Same epoch/merge rationale as `refreshConversations()`.
  public func refreshAgents() async {
    // Same guard as `refreshConversations()` above, same reason.
    guard !isTerminating else { return }
    guard case .success(let executable) = executableLocator() else { return }
    var attempt = 0
    while attempt < 2 {
      let epoch = directoryEpoch
      do {
        let rows = try await cli.listAgents(executable: executable)
        if epoch != directoryEpoch, attempt == 0 {
          attempt += 1
          continue
        }
        agents = Self.mergedByID(existing: agents, fresh: rows)
        agentsError = nil
        return
      } catch {
        if epoch != directoryEpoch, attempt == 0 {
          attempt += 1
          continue
        }
        agentsError = error.localizedDescription
        return
      }
    }
  }

  /// The composer's agent selector (Task 7, spec 3.2/3.7): `AgentCard`
  /// carries `ownership`, unlike the picker's plain `AgentRow` list.
  public func refreshAgentCards() async {
    guard !isTerminating else { return }
    guard case .success(let executable) = executableLocator() else { return }
    do {
      agentCards = try await cli.agentCards(executable: executable)
      agentCardsError = nil
    } catch {
      agentCardsError = error.localizedDescription
    }
  }

  /// Server rows keep the server's order; any row known only locally (not
  /// yet reflected in a listing that has not caught up) is appended after
  /// them rather than dropped.
  static func mergedByID<T: Identifiable>(existing: [T], fresh: [T]) -> [T] {
    let freshIDs = Set(fresh.map(\.id))
    return fresh + existing.filter { !freshIDs.contains($0.id) }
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
    // Round 1, Finding 4: shares `send()`'s connection-liveness gate — a
    // history request must not be admitted mid-startup, mid-shutdown, or
    // after `FATAL`. `executionMayContinue` is deliberately not part of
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

  func applyHistoryResult(_ result: JSONValue, key: String) {
    guard let info = ChatRecordDecoder.decodeHistoryResult(result) else { return }
    // Round 1, Finding 8: `decodeHistoryResult` happily decodes a `result`
    // object with no `messages` field at all into `messages: []`, which
    // would otherwise wipe every persisted row and the truncation marker.
    guard result["messages"]?.arrayValue != nil else {
      appendActivity("History result carried no messages.", raw: result, key: key)
      return
    }
    // Round 1, Finding 3: `decodeSession` defaults a missing/null `state` to
    // `"active"`, so applying `info.isArchived` unconditionally would clear a
    // legitimate read-only flag whenever the CLI sends `"state": null`. Apply
    // it only when the field is actually present — the presence check, not
    // the value, is what makes this correct.
    if result["state"]?.stringValue != nil {
      mutate(key) { $0.isReadOnly = info.isArchived }
    }
    applyHistory(info.messages, historyTruncated: info.historyTruncated, key: key)
  }

  /// Persisted messages replace persisted items; local items that never got
  /// marked persisted (`ChatModel.markPersisted`, set on a clean `TURN_END`)
  /// stay in the transcript, flagged unconfirmed, never deduplicated by text
  /// — two identical questions are two questions.
  ///
  /// Round 1, Finding 9: the surviving remainder keeps every item's original
  /// relative order — an activity row (a tool call, a refusal, an
  /// "abandoned" notice) interleaved with a still-local user/agent item must
  /// stay interleaved with it, not hoisted in front of every local item.
  func applyHistory(_ messages: [ChatHistoryMessage], historyTruncated: Bool, key: String) {
    mutate(key) { state in
      state.historyTruncated = historyTruncated
      let remainder = state.items.filter { !$0.isPersisted }.map { item -> TranscriptItem in
        guard item.kind != .activity else { return item }
        var copy = item
        copy.isUnconfirmed = true
        return copy
      }
      state.items = messages.map(ChatModel.historyItem) + remainder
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
    // Round 1, Finding 4: without this, an upload could be admitted mid-startup
    // (`self.controller` is assigned before `SESSION` arrives), during
    // `disconnect()`'s shutdown window, or after `FATAL` — the last of which
    // is the dangerous case, since `side_effects: possible` means a file can
    // land in the workspace while the UI reports the command as abandoned.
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
  public func continueAnyway() {
    mutate(conversationKey) { state in
      state.executionMayContinue = false
      state.uncertainOpID = nil
    }
    appendActivity(
      "You checked on the web and continued this conversation.", raw: nil, key: conversationKey)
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
  public func refreshFiles(executable: URL) async {
    guard !isTerminating, let id = sessionInfo?.sessionID else { return }
    do {
      let page = try await cli.conversationFilesPage(executable: executable, conversationID: id)
      sessionFiles = page.files
      sessionFilesTruncated = page.truncated
      filesError = nil
    } catch {
      filesError = (error as? AgnesCLIError)?.isCommandUnavailable == true
        ? Vocabulary.desktopUpdateCLI : error.localizedDescription
    }
  }

  public func download(file: ConversationFile, to destination: URL, executable: URL) async {
    guard !isTerminating, let id = sessionInfo?.sessionID else { return }
    do {
      try await cli.downloadConversationFile(
        executable: executable, conversationID: id, fileID: file.id, to: destination)
      filesError = nil
    } catch {
      filesError = error.localizedDescription
    }
  }

  /// Copy transcript: the whole thread from the CLI, never the capped
  /// in-memory history (spec 3.2).
  public func copyTranscript(executable: URL) async -> String? {
    guard !isTerminating, !isCopyingTranscript, let id = sessionInfo?.sessionID else { return nil }
    isCopyingTranscript = true
    defer { isCopyingTranscript = false }
    do {
      return try await cli.chatTranscriptMarkdown(executable: executable, conversationID: id)
    } catch {
      filesError = error.localizedDescription
      return nil
    }
  }
}
