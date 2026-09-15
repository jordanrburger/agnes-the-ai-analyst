import Foundation

extension ChatModel {
  // MARK: - Discovery

  /// Refreshed on screen entry, after every `CLI_EXIT`, and on demand.
  ///
  /// Generation-stamped: the fetch crosses an `await`, so a transition can
  /// land while it is in flight. A refresh started under an older connection
  /// must never overwrite `conversations`/`directoryError` with what it found
  /// under that older context after a newer one has already taken over.
  public func refreshConversations() async {
    guard case .success(let executable) = executableLocator() else { return }
    let generation = connectionGeneration
    do {
      let rows = try await cli.listChatSessions(executable: executable, limit: nil)
      guard generation == connectionGeneration else { return }
      conversations = rows
      directoryError = nil
    } catch {
      guard generation == connectionGeneration else { return }
      // Keep the last good rows; the list is a convenience, not the session.
      directoryError = error.localizedDescription
    }
  }

  /// Same generation-stamping rationale as `refreshConversations()`.
  public func refreshAgents() async {
    guard case .success(let executable) = executableLocator() else { return }
    let generation = connectionGeneration
    do {
      let rows = try await cli.listAgents(executable: executable)
      guard generation == connectionGeneration else { return }
      agents = rows
      directoryError = nil
    } catch {
      guard generation == connectionGeneration else { return }
      directoryError = error.localizedDescription
    }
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
    guard let controller, pending.history == nil else { return }
    let opID = nextOpID()
    pending.history = opID
    do {
      try await controller.send(.history(opID: opID))
    } catch {
      pending.history = nil
    }
  }

  func applyHistoryResult(_ result: JSONValue, key: String) {
    guard let info = ChatRecordDecoder.decodeHistoryResult(result) else { return }
    applyHistory(info.messages, historyTruncated: info.historyTruncated, key: key)
  }

  /// Persisted messages replace persisted items; local items that never got a
  /// server id stay **after** them, flagged unconfirmed, never deduplicated by
  /// text — two identical questions are two questions.
  func applyHistory(_ messages: [ChatHistoryMessage], historyTruncated: Bool, key: String) {
    mutate(key) { state in
      state.historyTruncated = historyTruncated
      let local = state.items.filter { !$0.isPersisted && $0.kind != .activity }
        .map { item -> TranscriptItem in
          var copy = item
          copy.isUnconfirmed = true
          return copy
        }
      let activity = state.items.filter { $0.kind == .activity }
      state.items = messages.map(ChatModel.historyItem) + activity + local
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
    // Reserve before suspending, exactly like `send`.
    guard let controller, pending.upload == nil, !currentState.isReadOnly else { return }
    let opID = nextOpID()
    let key = conversationKey
    pending.upload = opID
    do {
      try await controller.send(
        .upload(opID: opID, path: url.path, kind: kind.rawValue, asTable: asTable))
    } catch {
      pending.upload = nil
      appendUploadFailure(error.localizedDescription, key: key)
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

  private func appendUploadFailure(_ message: String, key: String) {
    mutate(key) { state in
      state.items.append(
        TranscriptItem(
          id: "activity-\(UUID().uuidString)",
          kind: .activity,
          role: "system",
          text: "Upload failed: \(message)"
        ))
    }
  }

  // MARK: - Uncertainty

  public var uncertainBannerText: String {
    "The previous request may still be running on the server. Cancel it (best effort), "
      + "start a new conversation, or check on the web and continue."
  }

  /// Best-effort policy, not admission protection: `/cancel` is a no-op before
  /// the sandbox handle exists and does not wait for the runner to stop, so
  /// the banner stays until the user explicitly resolves it.
  public func cancelUncertainTurn() async {
    guard let controller, let target = currentState.uncertainOpID, pending.cancel == nil else {
      return
    }
    let opID = nextOpID()
    pending.cancel = PendingCancel(opID: opID, target: target)
    do {
      try await controller.send(.cancel(opID: opID, targetOpID: target))
    } catch {
      pending.cancel = nil
    }
  }

  /// The one explicit clear. It is a user policy decision and is recorded as one.
  public func continueAnyway() {
    mutate(conversationKey) { state in
      state.executionMayContinue = false
      state.uncertainOpID = nil
      state.items.append(
        TranscriptItem(
          id: "activity-\(UUID().uuidString)",
          kind: .activity,
          role: "system",
          text: "You checked on the web and continued this conversation."
        ))
    }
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
}
