import AgnesCore
import Foundation
import Observation

@MainActor
@Observable
final class ConversationModel {
  enum Connection: Equatable {
    case idle
    case connecting
    case connected
    case reconnecting
    case offline
    case closed(String)
  }

  struct PendingSubmission: Equatable {
    let clientMsgID: String
    let itemID: String
    let text: String
  }

  static let reconnectDelays: [UInt64] = [1, 2, 5, 10]
  static let pingInterval: UInt64 = 20
  static let historyPageSize = 50
  static let presentation = "mobile"

  let sessionID: String
  let readTarget: AgentThreadTarget
  let agentName: String?

  private(set) var items: [TranscriptItem] = []
  private(set) var connection: Connection = .idle {
    didSet { if connection == .connected { patience.answered() } }
  }
  private(set) var patience = ServerPatience()
  private(set) var turnRunning = false
  private(set) var nextCursor: String?
  private(set) var loadingEarlier = false
  private(set) var loaded = false
  private(set) var notice: String?
  private(set) var loadError: String?
  private(set) var pending: PendingSubmission? { didSet { saveDraft() } }
  private(set) var turnNotice: String?
  private(set) var readOnly: String?
  private(set) var stopped: String?
  private(set) var sendCount = 0
  private(set) var finishCount = 0
  private(set) var activity: (kind: String, tool: String?)?
  private(set) var conversationArtifacts: [ConversationArtifactRow] = []
  var draft = "" { didSet { saveDraft() } }

  @ObservationIgnored private let api: any ConversationBackend
  @ObservationIgnored private let onUnauthorized: () -> Void
  @ObservationIgnored private let onRead: (String, Int) -> Void
  @ObservationIgnored private let onVisibilityChange: (String, Bool) -> Void
  @ObservationIgnored private let drafts: DraftStore?
  @ObservationIgnored private let pause: @Sendable (TimeInterval) async -> Void
  @ObservationIgnored private let approvalGate: ApprovalGate
  @ObservationIgnored private var checkingApprovals: Set<String> = []
  @ObservationIgnored private var draftOwner = 0
  @ObservationIgnored private var reducer = TranscriptReducer()
  @ObservationIgnored private var adapter = ChatFrameAdapter()
  @ObservationIgnored private var socket: ChatSocket?
  @ObservationIgnored private var listenTask: Task<Void, Never>?
  @ObservationIgnored private var pingTask: Task<Void, Never>?
  @ObservationIgnored private var reconnectTask: Task<Void, Never>?
  @ObservationIgnored private var flushTask: Task<Void, Never>?
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var failedAttempts = 0
  @ObservationIgnored private var awayFor: TimeInterval?
  @ObservationIgnored private var active = false
  @ObservationIgnored private var reconcileOnIdleReady = false
  @ObservationIgnored private var turnOpID: String?
  @ObservationIgnored private var acknowledgedSeq = 0
  @ObservationIgnored private var historyRevision = 0
  @ObservationIgnored private var visible = false
  @ObservationIgnored private var newestVisible = false
  @ObservationIgnored private var snapshotSeq: Int?
  private(set) var queuedMessage: String?

  init(
    sessionID: String, readTarget: AgentThreadTarget, api: any ConversationBackend,
    onUnauthorized: @escaping () -> Void, onRead: @escaping (String, Int) -> Void,
    onVisibilityChange: @escaping (String, Bool) -> Void = { _, _ in }, drafts: DraftStore? = nil,
    pause: @escaping @Sendable (TimeInterval) async -> Void = { try? await Task.sleep(for: .seconds($0)) },
    agentName: String? = nil, approvalGate: ApprovalGate = .askOwner
  ) {
    self.pause = pause
    self.agentName = agentName
    self.approvalGate = approvalGate
    self.sessionID = sessionID
    self.readTarget = readTarget
    self.api = api
    self.onUnauthorized = onUnauthorized
    self.onRead = onRead
    self.onVisibilityChange = onVisibilityChange
    self.drafts = drafts
    if let slot = drafts?.open(sessionID) {
      draftOwner = slot.owner
      draft = slot.restored?.text ?? ""
      if slot.restored?.unconfirmed == true { notice = PhoneText.messageNotConfirmed }
    }
  }

  private func saveDraft() {
    let text = draftIsBlank ? pending?.text : draft
    let unconfirmed = draftIsBlank || notice == PhoneText.messageNotConfirmed
    drafts?.save(text.map { DraftStore.Entry(text: $0, unconfirmed: unconfirmed) }, for: sessionID, owner: draftOwner)
  }

  static let readOnlyKinds: Set<String> = ["session_plugins_changed", "session_awaiting_import", "agent_deleted"]

  private var halted: Bool { readOnly != nil || stopped != nil }

  var awaitsOutput: Bool { ToolSteps.awaitsOutput(items, turnActive: turnRunning) }

  var activityLabel: String { ActivityLabel.label(kind: activity?.kind, tool: activity?.tool) }

  var suggestionItemID: String? {
    guard !turnRunning, pending == nil, readOnly == nil,
      let answer = items.lastIndex(where: { $0.kind == .agent && !$0.isOpen })
    else { return nil }
    let lastUser = items.lastIndex(where: { $0.kind == .user }) ?? -1
    guard answer > lastUser, !items[answer].actions.isEmpty else { return nil }
    return items[answer].id
  }

  func sendSuggestion(_ text: String) {
    if let resolved = AnswerExtras.resolvedBlanks(text) {
      prefill(resolved)
      return
    }
    guard canSendSuggestion else {
      if draftIsBlank {
        draft = text
      } else {
        notice = PhoneText.messageNotSent
      }
      return
    }
    send(text: text, fromDraft: false)
  }

  private var draftIsBlank: Bool {
    draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  func prefill(_ text: String) {
    draft = Self.draft(draft, adding: text)
  }

  static func draft(_ current: String, adding text: String) -> String {
    let kept = current.trimmingCharacters(in: .whitespacesAndNewlines)
    return kept.isEmpty ? text : current + "\n\n" + text
  }

  private var canSendSuggestion: Bool {
    readOnly == nil && connection == .connected && pending == nil && !turnRunning
  }

  var canSend: Bool {
    readOnly == nil && connection == .connected && pending == nil && !turnRunning
      && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  func activate() {
    guard !active else { return }
    active = true
    failedAttempts = 0
    Task { await recover() }
  }

  func suspend() {
    keepQueuedAsDraft()
    guard active else { return }
    active = false
    generation += 1
    reconnectTask?.cancel()
    reconnectTask = nil
    closeSocket()
    connection = stopped.map(Connection.closed) ?? .idle
  }

  func retry() {
    guard readOnly == nil else {
      let current = generation
      Task { await loadHistoryAfterHalt(generation: current) }
      return
    }
    stopped = nil
    reconnectTask?.cancel()
    reconnectTask = nil
    failedAttempts = 0
    active = true
    Task { await recover() }
  }

  func send() {
    send(text: draft, fromDraft: true)
  }

  func sendWhenReady(_ text: String) {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return }
    queuedMessage = trimmed
    sendDraftIfReady()
  }

  private func sendDraftIfReady() {
    guard let queued = queuedMessage else { return }
    if readOnly != nil {
      queuedMessage = nil
      draft = Self.draft(draft, adding: queued)
      return
    }
    guard connection == .connected, pending == nil, !turnRunning else { return }
    queuedMessage = nil
    send(text: queued, fromDraft: false)
  }

  private func keepQueuedAsDraft() {
    guard let queued = queuedMessage else { return }
    queuedMessage = nil
    draft = Self.draft(draft, adding: queued)
  }

  private func send(text raw: String, fromDraft: Bool) {
    let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !text.isEmpty, readOnly == nil else { return }
    guard pending == nil else {
      notice = PhoneText.oneAtATime
      return
    }
    guard let socket, connection == .connected else {
      notice = PhoneText.offline
      return
    }
    let frame = beginSubmission(text: text, clearDraft: fromDraft)
    Task {
      do { try await socket.send(frame) } catch { self.abandonPending() }
    }
  }

  func beginSubmission(text: String, clearDraft: Bool = true) -> JSONValue {
    let clientMsgID = UUID().uuidString.lowercased()
    let itemID = "local-\(clientMsgID)"
    items.append(TranscriptItem(id: itemID, kind: .user, role: "user", text: text, isUnconfirmed: true))
    pending = PendingSubmission(clientMsgID: clientMsgID, itemID: itemID, text: text)
    notice = nil
    if clearDraft { draft = "" }
    turnNotice = nil
    reducer.beginTurn()
    turnOpID = itemID
    turnRunning = true
    sendCount += 1
    return .object([
      "type": .string("user_msg"), "text": .string(text), "client_msg_id": .string(clientMsgID),
      "presentation": .string(Self.presentation),
    ])
  }

  func stop() {
    guard turnRunning, let socket else { return }
    Task { try? await socket.send(.object(["type": .string("cancel")])) }
  }

  func answerApproval(requestID: String, decision: ApprovalDecision) {
    guard decision != .deny, let card = items.card(requestID: requestID), case .approval(let request) = card.kind,
      request.ownerCheck
    else { return sendApproval(requestID: requestID, decision: decision) }
    guard card.phase.acceptsInput, checkingApprovals.insert(requestID).inserted else { return }
    Task {
      let outcome = await approvalGate.check(requestID)
      checkingApprovals.remove(requestID)
      guard items.card(requestID: requestID)?.phase.acceptsInput == true else { return }
      switch outcome {
      case .allowed: sendApproval(requestID: requestID, decision: decision)
      case .refused: items.updateCard(requestID: requestID) { $0.notice = PhoneText.approveNotConfirmed }
      case .noPasscode: items.updateCard(requestID: requestID) { $0.notice = PhoneText.approveNeedsPasscode }
      }
    }
  }

  private func sendApproval(requestID: String, decision: ApprovalDecision) {
    sendCardAnswer(
      requestID: requestID,
      frame: .object([
        "type": .string("approval_decision"), "request_id": .string(requestID),
        "decision": .string(decision.rawValue),
      ]))
  }

  func answerQuestion(requestID: String, answers: [String: String]) {
    sendCardAnswer(
      requestID: requestID,
      frame: .object([
        "type": .string("question_answer"), "request_id": .string(requestID),
        "answers": .object(answers.mapValues(JSONValue.string)),
      ]))
  }

  func dismissQuestion(requestID: String) {
    sendCardAnswer(
      requestID: requestID,
      frame: .object([
        "type": .string("question_answer"), "request_id": .string(requestID), "dismissed": .bool(true),
      ]))
  }

  enum CardSearch: Equatable, Sendable {
    case found
    case missing
    case unknown
  }

  static let maxSearchPages = 10
  static let searchTicks = 100
  static let retryTicks = 30
  static let maxRetryTicks = 600
  static let replayTicks = 15

  func locateCard(
    _ requestID: String,
    tick: @MainActor () async -> Void = { try? await Task.sleep(nanoseconds: 100_000_000) }
  ) async -> CardSearch {
    func present() -> Bool { items.card(requestID: requestID) != nil }
    return await Self.locate(
      present: present, ready: { self.loaded && self.connection == .connected },
      search: {
        await Self.searchPages(
          present: present, cursor: { self.nextCursor },
          load: {
            var waited = 0
            while self.loadingEarlier, waited < Self.searchTicks {
              waited += 1
              await tick()
            }
            await self.loadEarlier()
          })
      }, tick: tick)
  }

  static func locate(
    present: () -> Bool, ready: () -> Bool, search: () async -> CardSearch, tick: () async -> Void
  ) async -> CardSearch {
    var pause = retryTicks
    while !Task.isCancelled {
      if present() { return .found }
      guard ready() else {
        pause = retryTicks
        await tick()
        continue
      }
      var waited = 0
      while !present(), ready(), waited < replayTicks, !Task.isCancelled {
        waited += 1
        await tick()
      }
      guard present() || ready() else { continue }
      let outcome = await search()
      if outcome == .found || (outcome == .missing && ready()) { return outcome }
      waited = 0
      while !present(), ready(), waited < pause, !Task.isCancelled {
        waited += 1
        await tick()
      }
      pause = min(pause * 2, maxRetryTicks)
    }
    return .unknown
  }

  static func searchPages(
    present: () -> Bool, cursor: () -> String?, load: () async -> Void
  ) async -> CardSearch {
    var pages = 0
    while !present(), let before = cursor(), pages < maxSearchPages {
      guard !Task.isCancelled else { return .unknown }
      await load()
      pages += 1
      if !present(), cursor() == before { return .unknown }
    }
    return present() ? .found : .missing
  }

  func loadEarlier() async {
    guard let cursor = nextCursor, !loadingEarlier else { return }
    loadingEarlier = true
    defer { loadingEarlier = false }
    let startGeneration = generation
    let startRevision = historyRevision
    do {
      let page = try await api.history(sessionID: sessionID, cursor: cursor, limit: Self.historyPageSize)
      guard startGeneration == generation, startRevision == historyRevision else { return }
      let known = Set(items.map(\.id))
      items.insert(contentsOf: Self.items(from: page).filter { !known.contains($0.id) }, at: 0)
      nextCursor = page.nextCursor
    } catch {
      guard startGeneration == generation, startRevision == historyRevision else { return }
      handleFailure(error)
    }
  }

  enum Interruption: Equatable {
    case cancelled
    case interrupted(reason: String?)

    static let paused = Interruption.interrupted(reason: "turn_paused")
  }

  static func items(from page: HistoryPage) -> [TranscriptItem] {
    var result: [TranscriptItem] = []
    for message in page.messages {
      guard message.role == "assistant" else {
        result.append(TranscriptItem(historyMessage: message))
        continue
      }
      let start = result.count
      defer {
        if let extra = page.extras[message.id],
          let answer = result[start...].lastIndex(where: { $0.kind == .agent })
        {
          result[answer].raw = extra
        }
      }
      let interruption = interruption(of: message)
      if let parts = page.parts[message.id],
        let turn = turnItems(message, parts: parts, contentIsAnswer: interruption == nil || interruption == .paused)
      {
        result += turn.items
        if let interruption {
          result.append(notice(for: message, interruption: interruption, streamed: turn.streamed))
        }
        continue
      }
      result += legacySteps(for: message)
      let contentIsNotice = interruption == .interrupted(reason: "human_input_timeout")
      let item = TranscriptItem(historyMessage: message)
      if !contentIsNotice, !item.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        result.append(item)
      }
      if let interruption {
        result.append(
          notice(for: message, interruption: interruption, streamed: contentIsNotice ? "" : message.content))
      }
    }
    return result
  }

  static func interruption(of message: ChatHistoryMessage) -> Interruption? {
    for entry in message.toolCalls?.arrayValue ?? [] {
      if entry["interrupted"]?.boolValue == true { return .interrupted(reason: entry["reason"]?.stringValue) }
      if entry["cancelled"]?.boolValue == true { return .cancelled }
    }
    return nil
  }

  enum HistoryNotice: String {
    case stored
    case stopped
    case interrupted
    case interruptedBeforeWriting
    case paused

    var text: String? {
      switch self {
      case .stored: nil
      case .stopped: PhoneText.stopped
      case .interrupted: PhoneText.interrupted
      case .interruptedBeforeWriting: PhoneText.interruptedBeforeWriting
      case .paused: PhoneText.turnPaused
      }
    }

    static func of(_ item: TranscriptItem) -> HistoryNotice? {
      item.raw?["history_notice"]?.stringValue.flatMap(HistoryNotice.init(rawValue:))
    }
  }

  static func notice(for message: ChatHistoryMessage, interruption: Interruption, streamed: String)
    -> TranscriptItem
  {
    let stored = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
    let written = streamed.trimmingCharacters(in: .whitespacesAndNewlines)
    let kind: HistoryNotice
    if interruption == .paused {
      kind = .paused
    } else if !stored.isEmpty, stored.filter({ !$0.isWhitespace }) != written.filter({ !$0.isWhitespace }) {
      kind = .stored
    } else if interruption == .cancelled {
      kind = .stopped
    } else {
      kind = written.isEmpty ? .interruptedBeforeWriting : .interrupted
    }
    return TranscriptItem(
      id: "\(message.id)-interrupted", kind: .activity, role: "system", text: kind.text ?? stored,
      isPersisted: true, raw: .object(["history_notice": .string(kind.rawValue)]), createdAt: message.createdAt)
  }

  static func turnItems(_ message: ChatHistoryMessage, parts: [JSONValue], contentIsAnswer: Bool)
    -> (items: [TranscriptItem], streamed: String)?
  {
    let kinds = parts.compactMap { $0["type"]?.stringValue }
    guard kinds.contains("tool") || kinds.contains("text") else { return nil }
    var result: [TranscriptItem] = []
    var streamed: [String] = []
    for (index, part) in parts.enumerated() {
      switch part["type"]?.stringValue {
      case "text":
        let raw = part["text"]?.stringValue ?? ""
        guard !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { continue }
        let parsed = NextActionsTrailer.parse(raw)
        result.append(
          TranscriptItem(
            id: streamed.isEmpty ? message.id : "\(message.id)-text-\(index)", kind: .agent, role: "assistant",
            text: parsed.text, actions: parsed.actions, isPersisted: true,
            contentTruncated: message.contentTruncated, createdAt: message.createdAt))
        streamed.append(raw)
      case "tool":
        guard let tool = part["tool"]?.stringValue, !tool.isEmpty else { continue }
        let id = "\(message.id)-step-\(index)"
        let tags = part["tool_use_id"]?.stringValue.map { [ToolSteps.toolUseTag($0)] } ?? []
        result.append(
          TranscriptItem(
            id: id, kind: .activity, role: ToolSteps.callRole, text: tool, isPersisted: true, tags: tags, raw: part["args"]))
        if let output = part["result"], !output.isNull {
          result.append(
            TranscriptItem(
              id: id + "-result", kind: .activity, role: ToolSteps.resultRole, text: "Tool result", isPersisted: true,
              tags: tags, raw: output))
        }
      default:
        continue
      }
    }
    if streamed.isEmpty, contentIsAnswer {
      let item = TranscriptItem(historyMessage: message)
      if !item.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { result.append(item) }
    }
    return (result, streamed.joined())
  }

  static func legacySteps(for message: ChatHistoryMessage) -> [TranscriptItem] {
    (message.toolCalls?.arrayValue ?? []).enumerated().compactMap { index, call in
      guard let tool = call["tool"]?.stringValue, !tool.isEmpty else { return nil }
      return TranscriptItem(
        id: "\(message.id)-step-\(index)", kind: .activity, role: ToolSteps.callRole,
        text: tool, isPersisted: true, raw: call["args"])
    }
  }

  private func recover() async {
    generation += 1
    let current = generation
    reconnectTask = nil
    closeSocket()
    if readOnly != nil {
      connection = .idle
    } else if let stopped {
      connection = .closed(stopped)
    } else if failedAttempts == 0 {
      connection = .connecting
    }
    do {
      try await reloadHistory(replacingAll: true, generation: current)
    } catch {
      guard current == generation else { return }
      if handleFailure(error) { scheduleReconnect(generation: current, immediate: false) }
      return
    }
    guard current == generation, active, !halted else { return }
    reconcileOnIdleReady = true
    connect(generation: current)
  }

  private func reloadHistory(replacingAll: Bool, generation current: Int) async throws {
    historyRevision += 1
    let revision = historyRevision
    let page = try await api.history(sessionID: sessionID, cursor: nil, limit: Self.historyPageSize)
    guard revision == historyRevision, current == generation, replacingAll || !turnRunning else { return }
    let fresh = Self.items(from: page)
    if replacingAll {
      reducer.reset()
      adapter.reset()
      turnRunning = false
      turnOpID = nil
      items = fresh
      nextCursor = page.nextCursor
    } else if let firstID = fresh.first?.id, let index = items.firstIndex(where: { $0.id == firstID }) {
      let older = items[..<index].filter(\.isPersisted)
      items = Array(older) + fresh
    } else {
      items = fresh
      nextCursor = page.nextCursor
    }
    if let pending, !items.contains(where: { $0.id == pending.itemID }) {
      items.append(
        TranscriptItem(id: pending.itemID, kind: .user, role: "user", text: pending.text, isUnconfirmed: true))
    }
    loaded = true
    loadError = nil
    if let artifacts = AnswerExtras.conversationArtifacts(page.artifacts) { conversationArtifacts = artifacts }
    if let seq = page.agentPostSeq { snapshotSeq = seq }
    acknowledgeIfShown()
  }

  func setVisible(_ value: Bool) {
    visible = value
    onVisibilityChange(sessionID, value)
    acknowledgeIfShown()
  }

  func setNewestVisible(_ value: Bool) {
    newestVisible = value
    acknowledgeIfShown()
  }

  static func seqToAcknowledge(
    snapshotSeq: Int?, newestVisible: Bool, screenVisible: Bool, alreadyAcknowledged: Int
  ) -> Int? {
    guard let snapshotSeq, snapshotSeq > 0, newestVisible, screenVisible else { return nil }
    return snapshotSeq > alreadyAcknowledged ? snapshotSeq : nil
  }

  private func reconcileIfIdle() async {
    guard active else { return }
    await reconcile()
  }

  func reconcile() async {
    guard !turnRunning else { return }
    do {
      try await reloadHistory(replacingAll: false, generation: generation)
    } catch APIError.unauthorized {
      handleFailure(APIError.unauthorized)
    } catch {
      return
    }
  }

  private func acknowledgeIfShown() {
    guard
      let seq = Self.seqToAcknowledge(
        snapshotSeq: snapshotSeq, newestVisible: newestVisible, screenVisible: visible,
        alreadyAcknowledged: acknowledgedSeq)
    else { return }
    acknowledgedSeq = seq
    let api = api
    let target = readTarget
    let sessionID = sessionID
    Task {
      do {
        try await api.markRead(target, seq: seq)
        self.onRead(sessionID, seq)
      } catch {
        self.acknowledgedSeq = 0
      }
    }
  }

  private func connect(generation current: Int) {
    listenTask = Task {
      do {
        let ticket = try await api.ticket(sessionID: sessionID)
        guard current == generation, active else { return }
        if ticket.turnInFlight { turnRunning = true }
        let socket = api.openSocket(url: ticket.socketURL)
        self.socket = socket
        socket.start()
        startPing(socket, generation: current)
        for await event in socket.events {
          guard current == generation else { break }
          switch event {
          case .frame(let frame): handle(frame)
          case .closed(let code, let reason, let status):
            handleClose(code: code, reason: reason, httpStatus: status, generation: current)
          }
        }
      } catch {
        guard current == generation else { return }
        if handleFailure(error) { scheduleReconnect(generation: current, immediate: false) }
      }
    }
  }

  private func startPing(_ socket: ChatSocket, generation current: Int) {
    pingTask?.cancel()
    pingTask = Task {
      while !Task.isCancelled {
        try? await Task.sleep(nanoseconds: Self.pingInterval * 1_000_000_000)
        guard !Task.isCancelled, current == generation else { return }
        try? await socket.send(.object(["type": .string("ping")]))
      }
    }
  }

  private func handleClose(code: Int, reason: String?, httpStatus: Int?, generation current: Int) {
    socket = nil
    pingTask?.cancel()
    abandonPending()
    abandonSendingCards()
    guard current == generation, active else { return }
    if code == ChatSocket.sessionNotFoundCode {
      halt(PhoneText.conversationUnavailable, permanent: true)
      return
    }
    if code == ChatSocket.sessionRefusedCode {
      refuse(kind: reason, message: nil)
      return
    }
    let ticketRejected = code == ChatSocket.ticketRejectedCode || httpStatus == 401 || httpStatus == 403
    scheduleReconnect(generation: current, immediate: ticketRejected && failedAttempts == 0)
  }

  private func scheduleReconnect(generation current: Int, immediate: Bool) {
    guard current == generation, active, !halted else { return }
    failedAttempts += 1
    connection = failedAttempts > Self.reconnectDelays.count ? .offline : .reconnecting
    let delay = immediate ? 0 : Self.reconnectDelays[min(failedAttempts - 1, Self.reconnectDelays.count - 1)]
    let away = awayFor
    awayFor = nil
    reconnectTask = Task {
      if let away {
        await pause(away)
      } else if delay > 0 {
        try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
      }
      guard !Task.isCancelled, current == generation, active else { return }
      if let away { patience.waited(away) }
      await recover()
    }
  }

  func serverReturned() {
    guard active, !halted, reconnectTask != nil else { return }
    reconnectTask?.cancel()
    reconnectTask = nil
    Task { await recover() }
  }

  private func closeSocket() {
    pingTask?.cancel()
    pingTask = nil
    listenTask?.cancel()
    listenTask = nil
    flushTask?.cancel()
    flushTask = nil
    socket?.close()
    socket = nil
    abandonPending()
    abandonSendingCards()
  }

  private func abandonPending() {
    guard let pending else { return }
    self.pending = nil
    items.removeAll { $0.id == pending.itemID }
    notice = PhoneText.messageNotConfirmed
    if draftIsBlank { draft = pending.text }
  }

  private func abandonSendingCards() {
    for card in items.compactMap(\.card) {
      guard case .sending = card.phase else { continue }
      items.updateCard(requestID: card.requestID) {
        $0.phase = .uncertain
        $0.notice = Vocabulary.chatCardDeliveryUnconfirmed
      }
    }
  }

  private func sendCardAnswer(requestID: String, frame: JSONValue) {
    guard let card = items.card(requestID: requestID), card.phase.acceptsInput else { return }
    guard let socket, connection == .connected else {
      items.updateCard(requestID: requestID) { $0.notice = Vocabulary.chatCardNotSent }
      return
    }
    items.updateCard(requestID: requestID) {
      $0.phase = .sending(opID: requestID)
      $0.notice = nil
    }
    Task {
      do { try await socket.send(frame) } catch { self.abandonSendingCards() }
    }
  }

  @discardableResult
  private func handleFailure(_ error: Error) -> Bool {
    let apiError = error as? APIError ?? .transport(error.localizedDescription)
    awayFor = halted ? nil : patience.refused(apiError)
    guard error is APIError else {
      loadError = apiError.userMessage
      return true
    }
    switch apiError {
    case .unauthorized:
      suspend()
      onUnauthorized()
      return false
    case .agentsDisabled, .conversationsDisabled, .requiresPostgres, .chatAccessDenied, .chatDisabled:
      connection = .closed(apiError.userMessage)
      return false
    case .server(let status, _, _) where status == 404:
      connection = .closed(PhoneText.conversationUnavailable)
      return false
    default:
      loadError = loaded ? nil : apiError.userMessage
      return true
    }
  }

  func handle(_ frame: JSONValue) {
    for output in adapter.adapt(frame) {
      switch output {
      case .event(let event, let raw): apply(event, raw: raw)
      case .signal(let signal): apply(signal)
      }
    }
    scheduleFlush()
  }

  private func apply(_ event: AGUIEvent, raw: JSONValue) {
    switch event {
    case .textDelta, .toolCallStart, .toolCallEnd:
      turnRunning = true
      activity = nil
    case .textEnd, .runFinished:
      activity = nil
    default:
      break
    }
    if case .runError(let message, _) = event, raw["request_id"] == nil {
      turnNotice = message
      finishTurn(announce: false)
      return
    }
    _ = reducer.apply(event, opID: turnOpID, raw: raw, to: &items)
    if let requestID = (raw["event"] ?? raw)["request_id"]?.stringValue,
      let card = items.card(requestID: requestID), !card.phase.isOutstanding
    {
      approvalGate.settled(requestID)
    }
    pairToolResult(event, raw: raw)
    if case .textEnd = event { attachAnswerExtras(raw) }
    if case .runFinished = event { finishTurn() }
  }

  private func pairToolResult(_ event: AGUIEvent, raw: JSONValue) {
    switch event {
    case .toolCallStart, .toolCallEnd:
      guard let toolUseID = raw["tool_use_id"]?.stringValue, !toolUseID.isEmpty, let last = items.indices.last,
        items[last].kind == .activity
      else { return }
      items[last].tags.append(ToolSteps.toolUseTag(toolUseID))
    default:
      return
    }
  }

  private func attachAnswerExtras(_ raw: JSONValue) {
    if let artifacts = AnswerExtras.conversationArtifacts(raw["artifacts"]) { conversationArtifacts = artifacts }
    guard let sources = raw["sources"], let id = reducer.turnAgentItemID,
      let index = items.firstIndex(where: { $0.id == id })
    else { return }
    var extra = items[index].raw?.objectValue ?? [:]
    extra["sources"] = sources
    items[index].raw = .object(extra)
    items[index].revision += 1
  }

  private func apply(_ signal: TransportSignal) {
    switch signal {
    case .activity(let kind, let tool):
      guard !halted else { return }
      turnRunning = true
      activity = (kind, tool)
    case .ready(let inFlight):
      guard !halted else { return }
      failedAttempts = 0
      connection = .connected
      if inFlight == true {
        turnRunning = true
      } else if inFlight == false, pending == nil {
        if turnRunning { finishTurn(announce: false) }
        if reconcileOnIdleReady {
          reconcileOnIdleReady = false
          Task { await reconcileIfIdle() }
        }
      }
      sendDraftIfReady()
    case .acknowledged(let clientMsgID, _, _):
      guard let pending, clientMsgID == nil || clientMsgID == pending.clientMsgID else { return }
      items.markPersisted(itemID: pending.itemID)
      self.pending = nil
    case .submissionRefused(let clientMsgID, let reason, let message, let persisted):
      guard let pending, clientMsgID == nil || clientMsgID == pending.clientMsgID else { return }
      self.pending = nil
      if persisted {
        items.markPersisted(itemID: pending.itemID)
        notice = PhoneText.savedNotDelivered
      } else {
        items.removeAll { $0.id == pending.itemID }
        if draftIsBlank { draft = pending.text }
        notice = Self.refusalText(reason: reason, message: message)
      }
      if turnOpID == pending.itemID {
        reducer.flushBufferedText(into: &items)
        turnOpID = nil
        turnRunning = false
      }
    case .pong(let inFlight):
      if inFlight == false, turnRunning, pending == nil { finishTurn(announce: false) }
    case .turnState(_, let outcome, let execState):
      if outcome != nil || execState == "ended" {
        Task { await reconcileIfIdle() }
      }
    case .fullRefresh:
      Task { await reconcileIfIdle() }
    case .cancelResult:
      break
    case .cancelled:
      turnNotice = PhoneText.stopped
    case .sessionRefused(let kind, let message, let clientMsgID, let persisted):
      var savedNotDelivered = false
      if let pending, clientMsgID == nil || clientMsgID == pending.clientMsgID {
        self.pending = nil
        if persisted {
          items.markPersisted(itemID: pending.itemID)
          savedNotDelivered = true
        } else {
          items.removeAll { $0.id == pending.itemID }
          if draftIsBlank { draft = pending.text }
        }
      }
      refuse(kind: kind, message: message)
      if savedNotDelivered { notice = PhoneText.savedNotDelivered }
    case .questionAnswerRefused(let requestID, let reason):
      items.updateCard(requestID: requestID) {
        $0.phase = .awaiting
        $0.notice = reason == "concurrency_cap" ? Vocabulary.chatCardBusy : Vocabulary.chatCardNotSent
      }
    }
  }

  private func refuse(kind: String?, message: String?) {
    let permanent = kind.map(Self.readOnlyKinds.contains) ?? false
    halt(Self.sessionRefusalText(kind: kind, message: message), permanent: permanent)
  }

  private func halt(_ text: String, permanent: Bool) {
    guard !halted else { return }
    if permanent { readOnly = text } else { stopped = text }
    keepQueuedAsDraft()
    notice = nil
    generation += 1
    reconnectTask?.cancel()
    reconnectTask = nil
    failedAttempts = 0
    if turnRunning {
      reducer.flushBufferedText(into: &items)
      finishTurn(announce: false)
    }
    closeSocket()
    connection = permanent ? .idle : .closed(text)
    let current = generation
    Task { await self.loadHistoryAfterHalt(generation: current) }
  }

  private func loadHistoryAfterHalt(generation current: Int) async {
    do {
      try await reloadHistory(replacingAll: !loaded, generation: current)
    } catch {
      guard current == generation else { return }
      handleFailure(error)
    }
  }

  var refusedDraft: String? {
    guard readOnly != nil else { return nil }
    let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
    return text.isEmpty ? nil : draft
  }

  enum Destination {
    case newTopic
    case existing
  }

  static func draftToCarry(from current: ConversationModel?, to destination: Destination) -> String? {
    destination == .newTopic ? current?.refusedDraft : nil
  }

  func adoptDraft(_ text: String?) {
    guard let text, draft.isEmpty else { return }
    draft = text
  }

  static func sessionRefusalText(kind: String?, message: String?) -> String {
    if let message, !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return message }
    switch kind {
    case "session_plugins_changed": return PhoneText.sessionPluginsChanged
    case "session_awaiting_import": return PhoneText.sessionAwaitingImport
    case "agent_deleted": return PhoneText.agentDeleted
    case "session_runtime_unavailable": return PhoneText.sessionRuntimeUnavailable
    default: return PhoneText.conversationRefused
    }
  }

  private func finishTurn(announce: Bool = true) {
    flushTask?.cancel()
    flushTask = nil
    activity = nil
    _ = reducer.finishTurn(opID: turnOpID ?? "", tags: [], markPersisted: true, items: &items)
    turnOpID = nil
    turnRunning = false
    if announce { finishCount += 1 }
    Task { await reconcileIfIdle() }
  }

  private func scheduleFlush() {
    guard flushTask == nil, reducer.hasBufferedText else { return }
    flushTask = Task {
      try? await Task.sleep(nanoseconds: 80_000_000)
      guard !Task.isCancelled else { return }
      reducer.flushBufferedText(into: &items)
      flushTask = nil
      scheduleFlush()
    }
  }

  static func refusalText(reason: String, message: String?) -> String {
    switch reason {
    case "concurrency_cap": "Too many conversations are running. Try again in a moment."
    case "agent_paused": "This agent is paused."
    case "job_session_busy": "The agent is busy in this conversation. Try again when it has finished."
    default: message.map { "\(PhoneText.messageNotSent) (\($0))" } ?? PhoneText.messageNotSent
    }
  }
}
