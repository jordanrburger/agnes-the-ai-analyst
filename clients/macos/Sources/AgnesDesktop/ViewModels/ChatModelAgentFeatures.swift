import Foundation

public enum ReadAckPolicy {
  public static func seqToAcknowledge(
    snapshotSeq: Int?, newestVisible: Bool, windowKey: Bool, alreadyAcknowledged: Int?
  ) -> Int? {
    guard let snapshotSeq, snapshotSeq > 0, newestVisible, windowKey else { return nil }
    if let alreadyAcknowledged, alreadyAcknowledged >= snapshotSeq { return nil }
    return snapshotSeq
  }
}

extension ChatModel {
  public static let historyPageLimit = 200

  static func removingSealedPrefix(_ content: String, sealed: [String]) -> String {
    guard !sealed.isEmpty else { return content }
    var rest = Substring(content)
    for segment in sealed {
      let piece = segment.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !piece.isEmpty else { continue }
      let trimmed = rest.drop(while: \.isWhitespace)
      guard trimmed.hasPrefix(piece) else { return content }
      rest = trimmed.dropFirst(piece.count)
    }
    return String(rest.drop(while: \.isWhitespace))
  }

  public var rendersInteractiveCards: Bool {
    supports(.approve) && supports(.answer)
  }

  public func openAgentConversation(agentSlug: String, sessionID: String?) async {
    if let sessionID, !sessionID.isEmpty {
      await openAgentThread(sessionID: sessionID)
    } else {
      await openAgentMainConversation(agentSlug: agentSlug)
    }
  }

  public var canLoadEarlier: Bool {
    currentState.earlierCursor != nil && pending.earlier == nil && canIssueCommand
  }

  public var isLoadingEarlier: Bool { pending.earlier != nil }

  public func loadEarlier() async {
    guard let controller, canIssueCommand, pending.earlier == nil,
      let cursor = currentState.earlierCursor
    else { return }
    let opID = nextOpID()
    let key = conversationKey
    pending.earlier = opID
    do {
      try await controller.send(
        .historyPage(opID: opID, before: cursor, limit: Self.historyPageLimit))
    } catch {
      pending.earlier = nil
      appendActivity(
        "Earlier messages could not be requested: \(error.localizedDescription)", raw: nil, key: key)
    }
  }

  func applyEarlierPage(_ result: JSONValue, key: String) {
    guard let page = ChatRecordDecoder.decodeHistoryResult(result),
      result["messages"]?.arrayValue != nil
    else {
      appendActivity("Earlier messages result carried no messages.", raw: result, key: key)
      return
    }
    mutate(key) { state in
      let known = Set(state.items.map(\.id))
      let older = page.messages.filter { !known.contains($0.id) }.map(ChatModel.historyItem)
      state.items = older + state.items
      state.earlierCursor = page.hasMore == false ? nil : page.before
      state.hasLoadedEarlier = true
      if state.earlierCursor == nil { state.historyTruncated = false }
    }
  }

  func applyLatestPage(_ messages: [ChatHistoryMessage], key: String) {
    mutate(key) { state in
      let pageIDs = Set(messages.map(\.id))
      let older = state.items.filter { $0.isPersisted && !pageIDs.contains($0.id) }
      let remainder = state.items.filter { !$0.isPersisted }.map { item -> TranscriptItem in
        guard item.kind != .activity, item.kind != .card else { return item }
        var copy = item
        copy.isUnconfirmed = true
        return copy
      }
      state.items = older + messages.map(ChatModel.historyItem) + remainder
    }
  }

  public func reconcileWatermark(sessionID: String, railSeq: Int) async {
    guard let controller, canIssueCommand, turn == .idle, pending.watermark == nil,
      pending.history == nil, sessionInfo?.sessionID == sessionID, conversationKey == sessionID
    else { return }
    if let known = currentState.agentPostSeq, known >= railSeq { return }
    if let attempted = reconciledRailSeq[sessionID], attempted >= railSeq { return }
    let opID = nextOpID()
    pending.watermark = opID
    watermarkAttempt = (sessionID, railSeq)
    do {
      try await controller.send(.historyPage(opID: opID, before: nil, limit: Self.historyPageLimit))
    } catch {
      if pending.watermark == opID {
        pending.watermark = nil
        watermarkAttempt = nil
      }
    }
  }

  public func setTranscriptBottomVisible(_ visible: Bool) {
    guard isTranscriptBottomVisible != visible else { return }
    isTranscriptBottomVisible = visible
    visibleGeneration = visible ? snapshotGeneration : nil
    evaluateReadAck()
  }

  public func reportTranscriptBottomVisible(generation: Int) {
    guard generation == snapshotGeneration else { return }
    isTranscriptBottomVisible = true
    visibleGeneration = generation
    evaluateReadAck()
  }

  func noteSnapshot() {
    snapshotGeneration += 1
    isTranscriptBottomVisible = false
    visibleGeneration = nil
  }

  public func setWindowKey(_ key: Bool) {
    guard isWindowKey != key else { return }
    isWindowKey = key
    evaluateReadAck()
  }

  func evaluateReadAck() {
    guard let sessionID = sessionInfo?.sessionID, conversationKey == sessionID else { return }
    let state = state(for: sessionID)
    guard
      let seq = ReadAckPolicy.seqToAcknowledge(
        snapshotSeq: state.agentPostSeq,
        newestVisible: isTranscriptBottomVisible && visibleGeneration == snapshotGeneration,
        windowKey: isWindowKey, alreadyAcknowledged: acknowledgedSeq[sessionID])
    else { return }
    acknowledgedSeq[sessionID] = seq
    onReadAckCandidate?(sessionID, seq)
  }

  func readAckFailed(sessionID: String, seq: Int) {
    if acknowledgedSeq[sessionID] == seq { acknowledgedSeq[sessionID] = nil }
  }

  func card(requestID: String, key: String) -> InteractiveCard? {
    state(for: key).items.first { $0.id == Self.cardItemID(requestID) }?.card
  }

  static func cardItemID(_ requestID: String) -> String { "card-\(requestID)" }

  func updateCard(requestID: String, key: String, _ body: (inout InteractiveCard) -> Void) {
    mutate(key) { state in
      guard let index = state.items.firstIndex(where: { $0.id == Self.cardItemID(requestID) }),
        var card = state.items[index].card
      else { return }
      body(&card)
      state.items[index].card = card
      state.items[index].revision += 1
    }
  }

  func applyCardEvent(_ event: InteractiveCardEvent, key: String) {
    switch event {
    case .request(let card):
      let id = Self.cardItemID(card.requestID)
      guard !state(for: key).items.contains(where: { $0.id == id }) else { return }
      mutate(key) {
        $0.items.append(
          TranscriptItem(id: id, kind: .card, role: "system", text: "", card: card))
      }
      scheduleCardExpiry(card, key: key)
    case .resolved(let requestID, let decision, let answers):
      cardExpiryTasks.removeValue(forKey: requestID)?.cancel()
      updateCard(requestID: requestID, key: key) {
        $0.phase = .resolved(decision: decision, answers: answers)
        $0.notice = nil
      }
    case .deliveryFailed(let requestID):
      cardExpiryTasks.removeValue(forKey: requestID)?.cancel()
      updateCard(requestID: requestID, key: key) {
        $0.phase = .deliveryFailed
        $0.notice = nil
      }
    }
  }

  func retireOutstandingCards(key: String, turnOpID: String?) {
    let outstanding = state(for: key).items.compactMap(\.card).filter { card in
      card.phase.isOutstanding && (turnOpID == nil || card.turnOpID == nil || card.turnOpID == turnOpID)
    }
    for card in outstanding {
      cardExpiryTasks.removeValue(forKey: card.requestID)?.cancel()
      updateCard(requestID: card.requestID, key: key) { $0.phase = .retired }
    }
    for (opID, requestID) in pending.cardOps
    where outstanding.contains(where: { $0.requestID == requestID }) {
      pending.cardOps[opID] = nil
    }
  }

  private func scheduleCardExpiry(_ card: InteractiveCard, key: String) {
    guard let seconds = card.timeoutSeconds, seconds > 0 else { return }
    let requestID = card.requestID
    cardExpiryTasks[requestID] = Task { [weak self] in
      try? await Task.sleep(nanoseconds: UInt64(seconds) * 1_000_000_000)
      guard !Task.isCancelled, let self else { return }
      self.cardExpiryTasks[requestID] = nil
      guard self.card(requestID: requestID, key: key)?.phase.isOutstanding == true else { return }
      self.updateCard(requestID: requestID, key: key) { $0.phase = .expired }
    }
  }

  public func approve(requestID: String, decision: ApprovalDecision) async {
    await submitCard(requestID: requestID) { opID in
      .approve(opID: opID, requestID: requestID, decision: decision.rawValue)
    }
  }

  public func answer(requestID: String, answers: [String: String]) async {
    guard !answers.isEmpty else { return }
    await submitCard(requestID: requestID) { opID in
      .answer(opID: opID, requestID: requestID, answers: answers)
    }
  }

  public func dismiss(requestID: String) async {
    await submitCard(requestID: requestID) { opID in
      .answer(opID: opID, requestID: requestID, answers: nil)
    }
  }

  private func submitCard(requestID: String, command: (String) -> ChatCommand) async {
    let key = conversationKey
    guard let controller, canIssueCommand, rendersInteractiveCards,
      card(requestID: requestID, key: key)?.phase == .awaiting
    else { return }
    let opID = nextOpID()
    pending.cardOps[opID] = requestID
    updateCard(requestID: requestID, key: key) {
      $0.phase = .sending(opID: opID)
      $0.notice = nil
    }
    do {
      try await controller.send(command(opID))
    } catch {
      pending.cardOps[opID] = nil
      updateCard(requestID: requestID, key: key) { card in
        guard card.phase == .sending(opID: opID) else { return }
        card.phase = .awaiting
        card.notice = Vocabulary.chatCardNotSent
      }
    }
  }

  func applyCardOpResult(_ result: JSONValue, requestID: String, key: String) {
    let delivered = result["delivered"]?.boolValue
    let outcome = result["outcome"]?.stringValue
    let reason = result["reason"]?.stringValue
    updateCard(requestID: requestID, key: key) { card in
      guard case .sending = card.phase else { return }
      switch outcome {
      case "accepted_local" where delivered == true, "published" where delivered == true:
        card.phase = .delivered
      case "no_destination":
        card.phase = .retired
        card.notice = Vocabulary.chatCardNobodyWaiting
      case "failed" where reason == "unknown_request":
        card.phase = .retired
        card.notice = Vocabulary.chatCardAlreadyClosed
      default:
        card.phase = .uncertain
        card.notice = Vocabulary.chatCardDeliveryUnconfirmed
      }
    }
  }

  func applyCardOpError(_ error: ChatCLIError, requestID: String, key: String) {
    updateCard(requestID: requestID, key: key) { card in
      guard case .sending = card.phase else { return }
      switch (error.code, error.reason) {
      case ("bad_request", "busy"), ("transport_error", "abandoned_backlog"):
        card.phase = .awaiting
        card.notice = Vocabulary.chatCardBusy
      case ("bad_request", _):
        card.phase = .retired
        card.notice = Vocabulary.chatCardNotSent
      default:
        card.phase = .uncertain
        card.notice = Vocabulary.chatCardDeliveryUnconfirmed
      }
    }
  }
}
