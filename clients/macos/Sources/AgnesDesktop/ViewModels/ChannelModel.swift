import Foundation

@MainActor
public final class ChannelModel: ObservableObject {
  public static let pageSize = 100
  public static let fetchLimit = 200
  public static let activePollInterval: TimeInterval = 5
  public static let idlePollInterval: TimeInterval = 20
  public static let fastPollWindow: TimeInterval = 30
  public static let maxBackoffFactor = 8.0
  public static let maxTurnStatusFailures = 3
  public static let pollFailuresBeforeNotice = 3
  public static let turnDeadline: TimeInterval = 15 * 60

  @Published public private(set) var channelID: String?
  @Published public private(set) var channel: ChannelDetail?
  @Published public private(set) var openThreads: [ChannelThread] = []
  @Published public private(set) var doneThreads: [ChannelThread]?
  @Published public private(set) var showsDoneThreads = false
  @Published public private(set) var threadID: String?
  @Published public private(set) var currentThread: ChannelThread?
  @Published public private(set) var hasLoadedThreads = false
  @Published public private(set) var listingError: String?
  @Published public private(set) var messages: [ChannelMessage] = []
  @Published public private(set) var threadClosed = false
  @Published public private(set) var readSeq = 0
  @Published public private(set) var runningTurn: ChannelTurn?
  @Published public private(set) var turnOutcome: ChannelTurnOutcome?
  @Published public private(set) var lockedReason: String?
  @Published public private(set) var actionError: String?
  @Published public private(set) var topicError: String?
  @Published public private(set) var showsRefreshNotice = false
  @Published public private(set) var isLoading = false
  @Published public private(set) var isLoadingEarlier = false
  @Published public private(set) var sendingThreadIDs: Set<String> = []
  @Published public private(set) var threadLoadError: String?
  @Published public private(set) var isStopping = false
  @Published public var draft = ""
  @Published public var askAgent = false
  @Published public private(set) var possibleDuplicateText: String?
  @Published public private(set) var members: [ChannelMember] = []

  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?
  public var onReadChanged: (@MainActor (_ channelID: String, _ unreadDelta: Int) -> Void)?

  private let cli: any AgnesCLIProviding
  private let scheduler: any RefreshScheduling
  private let clock: () -> Date
  private let probe: CLIFeatureProbe
  private var executable: URL?
  private var generation = 0
  private var visit = 0
  private var immediatePollTask: Task<Void, Never>?
  private var fetchedTo = 0
  private var trackedTurnID: String?
  private var trackedSince: Date?
  private var turnStatusFailures = 0
  private var pollFailures = 0
  private var fastUntil: Date?
  private var seenThrough = 0
  private var acknowledgedSeq = 0
  private var isAcknowledging = false
  private var isWindowKey = false
  private var isVisible = false
  private var isAppActive = true
  private var isPolling = false
  private var pollRequested = false
  private var pollTask: Task<Void, Never>?
  private var drafts: [String: StoredDraft] = [:]
  private var threadNotes: [String: String] = [:]
  private var needsReload = false
  private var resumeThreadID: String?
  private var reloadTask: Task<Void, Never>?
  private var membersTask: Task<Void, Never>?
  private var membersEpoch = 0

  private var selection = 0

  private struct StoredDraft {
    var text: String
    var ask: Bool
    var possibleDuplicate: String?
  }

  public init(
    cli: any AgnesCLIProviding = AgnesCLIClient(),
    scheduler: any RefreshScheduling = SystemRefreshScheduler(),
    clock: @escaping () -> Date = Date.init,
    probe: CLIFeatureProbe = .shared
  ) {
    self.cli = cli
    self.scheduler = scheduler
    self.clock = clock
    self.probe = probe
  }

  public var selectedThread: ChannelThread? {
    guard let threadID else { return nil }
    return listedThread(threadID) ?? (currentThread?.id == threadID ? currentThread : nil)
  }

  private func listedThread(_ id: String) -> ChannelThread? {
    openThreads.first { $0.id == id } ?? doneThreads?.first { $0.id == id }
  }

  static func remainingDraft(current: String, submitted: String) -> String {
    if current == submitted { return "" }
    guard current.hasPrefix(submitted) else { return current }
    return String(current.dropFirst(submitted.count).drop { $0.isWhitespace })
  }

  public var agentName: String { channel?.displayAgentName ?? "" }

  public var isSending: Bool { threadID.map(sendingThreadIDs.contains) ?? false }

  var isPollLoopRunning: Bool { pollTask != nil }

  public var showsPossibleDuplicate: Bool {
    guard let possibleDuplicateText else { return false }
    return draft.hasPrefix(possibleDuplicateText)
  }

  static func isLocalRefusal(_ error: Error) -> Bool {
    if error is CocoaError { return true }
    guard let cliError = error as? AgnesCLIError else { return false }
    switch cliError {
    case .typed(let code, _):
      return code == "message_file_unreadable" || code == AgnesCLIError.commandUnavailableCode
    case .commandFailed(let exitCode, _):
      return exitCode == 2
    default:
      return false
    }
  }

  public var isReadOnly: Bool { threadClosed || channel?.isArchived == true || lockedReason != nil }

  public var visibleOutcome: ChannelTurnOutcome? {
    guard let turnOutcome else { return nil }
    let noted = messages.contains { $0.authorKind == .system && $0.turnID == turnOutcome.turnID }
    return noted ? nil : turnOutcome
  }

  public var askBlockedReason: String? {
    guard let channel else { return nil }
    if runningTurn != nil { return Vocabulary.channelsAskAnswering }
    if threadClosed { return Vocabulary.channelsAskTopicDone }
    guard channel.canAskAgent == false else { return nil }
    switch channel.askAgentRefusal {
    case "channel_scope_not_shared": return Vocabulary.channelsAskPausedScope
    case "channel_sealed": return Vocabulary.channelsAskPausedSealed
    default: return ChannelText.knownReason(channel.askAgentRefusal) ?? Vocabulary.channelsAskUnavailable
    }
  }

  public var composerHint: String {
    if let askBlockedReason { return askBlockedReason }
    guard channel?.agentSlug?.isEmpty == false else { return Vocabulary.channelsMentionHint }
    return Vocabulary.channelsAskHint(agent: agentName)
  }

  public var canSend: Bool {
    !isReadOnly && !isSending && threadID != nil
      && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  public var canStopRunningTurn: Bool {
    guard let runningTurn, let channel else { return false }
    return channel.isManager || (runningTurn.actorUserID != nil && runningTurn.actorUserID == channel.viewerUserID)
  }

  public func authorLabel(_ message: ChannelMessage) -> String {
    switch message.authorKind {
    case .agent: return agentName
    case .system: return ""
    case .person:
      if let author = message.authorUserID, author == channel?.viewerUserID { return Vocabulary.channelsYou }
      return message.authorName ?? Vocabulary.channelsSomeone
    }
  }

  public var workingText: String? {
    guard let runningTurn else { return nil }
    let who: String
    if let actor = runningTurn.actorUserID, actor == channel?.viewerUserID {
      who = Vocabulary.channelsYou
    } else {
      who = runningTurn.actorName ?? Vocabulary.channelsAMember
    }
    return Vocabulary.channelsWorking(who: who, agent: agentName)
  }

  public var hasEarlierMessages: Bool { (messages.first?.seq ?? 1) > 1 }

  static func merged(_ existing: [ChannelMessage], _ incoming: [ChannelMessage]) -> [ChannelMessage] {
    var bySeq = Dictionary(existing.map { ($0.seq, $0) }, uniquingKeysWith: { first, _ in first })
    for message in incoming where bySeq[message.seq] == nil {
      bySeq[message.seq] = message
    }
    return bySeq.values.sorted { $0.seq < $1.seq }
  }

  private(set) var answerBlocks: [Int: [AgentMarkdownBlock]] = [:]

  private func merge(_ incoming: [ChannelMessage]) {
    for message in incoming where message.authorKind == .agent && answerBlocks[message.seq] == nil {
      answerBlocks[message.seq] = AgentMarkdownParser.parse(message.body)
    }
    messages = Self.merged(messages, incoming)
  }

  public func open(channelID: String, executable: URL?) async {
    self.executable = executable
    selection += 1
    if needsReload, self.channelID == channelID {
      await scheduleReload(channelID: channelID).value
      return
    }
    reloadTask?.cancel()
    reloadTask = nil
    if self.channelID == channelID, lockedReason == nil, channel != nil, hasLoadedThreads {
      await refreshListing()
      return
    }
    await load(channelID: channelID, preferThread: nil)
  }

  private func scheduleReload(channelID: String) -> Task<Void, Never> {
    if let reloadTask { return reloadTask }
    let prefer = resumeThreadID
    let token = selection
    let task = Task { [weak self] in
      guard let self else { return }
      await self.load(channelID: channelID, preferThread: prefer, token: token)
      if self.selection == token { self.reloadTask = nil }
    }
    reloadTask = task
    return task
  }

  private func load(channelID: String, preferThread: String?, token: Int? = nil) async {
    let token = token ?? selection
    guard token == selection, !Task.isCancelled else { return }
    resetChannel()
    self.channelID = channelID
    let gen = generation
    let isCurrent: @MainActor () -> Bool = { [weak self] in
      guard let self else { return false }
      return gen == self.generation && token == self.selection && self.channelID == channelID
    }
    isLoading = true
    defer { if gen == generation { isLoading = false } }
    guard let executable else { return }
    loadMembers(channelID: channelID, executable: executable)
    let cli = self.cli
    async let detailLoad = cli.channelShow(executable: executable, channelID: channelID)
    async let threadsLoad = cli.channelThreads(
      executable: executable, channelID: channelID, includeClosed: false)
    do {
      let detail = try await detailLoad
      guard isCurrent() else { return }
      channel = detail
      let threads = try await threadsLoad
      guard isCurrent() else { return }
      openThreads = threads.filter { !$0.isClosed }
      hasLoadedThreads = true
      listingError = nil
      if let pick = preferThread ?? openThreads.first?.id {
        await selectThread(pick)
      }
    } catch {
      guard isCurrent() else { return }
      handleListingFailure(error)
    }
  }

  private func loadMembers(channelID: String, executable: URL) {
    membersTask?.cancel()
    let epoch = membersEpoch
    let cli = self.cli
    membersTask = Task { [weak self] in
      let loaded = try? await cli.channelMembers(executable: executable, channelID: channelID)
      guard let self, let loaded, !Task.isCancelled, epoch == self.membersEpoch,
        self.channelID == channelID, self.lockedReason == nil
      else { return }
      self.members = loaded
    }
  }

  private func clearMembers() {
    membersTask?.cancel()
    membersTask = nil
    membersEpoch += 1
    members = []
  }

  public var mentionOptions: [ChannelMentionOption] {
    ChannelMention.options(channel: channel, members: members)
  }

  public func retryListing() async {
    guard let channelID else { return }
    await load(channelID: channelID, preferThread: nil)
  }

  public func refreshListing() async {
    guard let channelID, let executable, lockedReason == nil, !needsReload else { return }
    let gen = generation
    let epoch = membersEpoch
    let cli = self.cli
    async let membersLoad = try? cli.channelMembers(executable: executable, channelID: channelID)
    do {
      let detail = try await cli.channelShow(executable: executable, channelID: channelID)
      guard gen == generation else { return }
      channel = detail
      let threads = try await cli.channelThreads(
        executable: executable, channelID: channelID, includeClosed: showsDoneThreads)
      guard gen == generation else { return }
      apply(threads: threads, includesDone: showsDoneThreads)
      hasLoadedThreads = true
      listingError = nil
      if let fresh = await membersLoad, epoch == membersEpoch, self.channelID == channelID,
        lockedReason == nil
      {
        members = fresh
      }
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation else { return }
      if hasLoadedThreads {
        if handleLock(error) { return }
        if (error as? AgnesCLIError)?.isAuthenticationFailure == true { onAuthenticationFailure?(error) }
      } else {
        handleListingFailure(error)
      }
    }
  }

  private func apply(threads: [ChannelThread], includesDone: Bool) {
    openThreads = threads.filter { !$0.isClosed }
    let openIDs = Set(openThreads.map(\.id))
    if includesDone {
      doneThreads = threads.filter(\.isClosed)
    } else {
      doneThreads?.removeAll { openIDs.contains($0.id) }
    }
    guard let threadID else { return }
    if let listed = listedThread(threadID) {
      currentThread = listed
      threadClosed = listed.isClosed
    } else if !includesDone {
      threadClosed = true
    }
  }

  private func handleListingFailure(_ error: Error) {
    if error is CancellationError { return }
    if handleLock(error) { return }
    if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
      onAuthenticationFailure?(error)
      return
    }
    if case .typed(let code, _) = error as? AgnesCLIError, let known = ChannelText.knownReason(code) {
      listingError = known
    } else {
      listingError = Vocabulary.channelsLoadFailed
    }
  }

  public func toggleDoneThreads() async {
    showsDoneThreads.toggle()
    guard showsDoneThreads else {
      doneThreads = nil
      return
    }
    guard let channelID, let executable else { return }
    let gen = generation
    topicError = nil
    do {
      let threads = try await cli.channelThreads(
        executable: executable, channelID: channelID, includeClosed: true)
      guard gen == generation else { return }
      apply(threads: threads, includesDone: true)
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation else { return }
      showsDoneThreads = false
      if !handleLock(error) { topicError = Vocabulary.channelsDoneTopicsFailed }
    }
  }

  public func selectThread(_ id: String) async {
    guard lockedReason == nil, let executable else { return }
    let listed = listedThread(id)
    resetThread()
    threadID = id
    currentThread = listed
    if let stored = drafts.removeValue(forKey: id) {
      draft = stored.text
      askAgent = stored.ask
      possibleDuplicateText = stored.possibleDuplicate
    }
    actionError = threadNotes.removeValue(forKey: id)
    let gen = generation
    threadClosed = selectedThread?.isClosed ?? false
    readSeq = selectedThread?.readSeq ?? 0
    fetchedTo = max(0, (selectedThread?.messageCount ?? 0) - Self.pageSize)
    isLoading = true
    defer { if gen == generation { isLoading = false } }
    do {
      try await fetchNew(executable: executable, generation: gen)
      guard gen == generation else { return }
      threadLoadError = nil
      if let turn = runningTurn, turn.actorUserID == channel?.viewerUserID { track(turn) }
      restartPolling()
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation else { return }
      if handleLock(error) { return }
      if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
        onAuthenticationFailure?(error)
      }
      if case .typed(let code, _) = error as? AgnesCLIError, let known = ChannelText.knownReason(code) {
        threadLoadError = known
      } else {
        threadLoadError = Vocabulary.channelsLoadFailed
      }
      pollFailures = 1
      restartPolling()
    }
  }

  public func retryThread() async {
    await poll()
  }

  private func fetchNew(
    executable: URL, generation gen: Int, isCurrent: @escaping @MainActor () -> Bool = { true }
  ) async throws {
    guard let threadID else { return }
    var more = true
    while more {
      let page = try await cli.channelMessages(
        executable: executable, threadID: threadID, afterSeq: fetchedTo, limit: Self.fetchLimit)
      guard gen == generation, isCurrent() else { return }
      apply(page: page)
      more = page.hasMore && !page.messages.isEmpty
    }
  }

  private func apply(page: ChannelMessagePage) {
    readSeq = max(readSeq, page.readSeq)
    threadClosed = page.threadClosed
    if let turn = page.turn, turn.status == .running {
      runningTurn = turn
    } else if trackedTurnID == nil || runningTurn?.id != trackedTurnID {
      runningTurn = nil
    }
    merge(page.messages)
    let newest = page.messages.map(\.seq).max() ?? 0
    fetchedTo = max(fetchedTo, newest)
    if !page.hasMore { fetchedTo = max(fetchedTo, page.lastSeq) }
    evaluateReadAck()
  }

  public func loadEarlier() async {
    guard let threadID, let executable, let first = messages.first?.seq, first > 1, !isLoadingEarlier
    else { return }
    let gen = generation
    let upTo = first - 1
    let after = max(0, upTo - Self.pageSize)
    isLoadingEarlier = true
    defer { if gen == generation { isLoadingEarlier = false } }
    do {
      let page = try await cli.channelMessages(
        executable: executable, threadID: threadID, afterSeq: after, limit: upTo - after)
      guard gen == generation else { return }
      merge(page.messages)
      evaluateReadAck()
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation else { return }
      if !handleLock(error) { actionError = Vocabulary.channelsEarlierFailed }
    }
  }

  func poll() async {
    guard lockedReason == nil, threadID != nil, let executable else { return }
    guard !isPolling else {
      pollRequested = true
      return
    }
    isPolling = true
    let gen = generation
    let visitAtStart = visit
    let isCurrent: @MainActor () -> Bool = { [weak self] in
      guard let self else { return false }
      return gen == self.generation && visitAtStart == self.visit
    }
    defer { finishPoll(generation: gen) }
    do {
      try await fetchNew(executable: executable, generation: gen, isCurrent: isCurrent)
      guard isCurrent() else { return }
      pollFailures = 0
      showsRefreshNotice = false
      threadLoadError = nil
    } catch is CancellationError {
      return
    } catch {
      guard isCurrent() else { return }
      if handleLock(error) { return }
      pollFailures += 1
      if pollFailures >= Self.pollFailuresBeforeNotice {
        showsRefreshNotice = true
        if trackedTurnID == nil { runningTurn = nil }
      }
    }
    guard isCurrent() else { return }
    await checkTrackedTurn(executable: executable, generation: gen)
  }

  private func checkTrackedTurn(executable: URL, generation gen: Int) async {
    guard let turnID = trackedTurnID, gen == generation else { return }
    do {
      let turn = try await cli.channelTurn(executable: executable, turnID: turnID, stop: false)
      guard gen == generation, trackedTurnID == turnID else { return }
      turnStatusFailures = 0
      if turn.status == .running {
        if let since = trackedSince, clock().timeIntervalSince(since) > Self.turnDeadline {
          finishTracking(.lost(turnID: turnID))
        }
        return
      }
      finishTracking(ChannelTurnOutcome.ended(turn))
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation, trackedTurnID == turnID else { return }
      if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
        onAuthenticationFailure?(error)
      }
      turnStatusFailures += 1
      if turnStatusFailures >= Self.maxTurnStatusFailures {
        finishTracking(.lost(turnID: turnID))
      }
    }
  }

  private func track(_ turn: ChannelTurn) {
    guard trackedTurnID != turn.id else { return }
    turnOutcome = nil
    turnStatusFailures = 0
    if turn.status == .running {
      trackedTurnID = turn.id
      trackedSince = clock()
      runningTurn = turn
    } else {
      finishTracking(ChannelTurnOutcome.ended(turn), turnID: turn.id)
    }
  }

  private func finishTracking(_ outcome: ChannelTurnOutcome?, turnID: String? = nil) {
    let id = turnID ?? trackedTurnID
    trackedTurnID = nil
    trackedSince = nil
    turnOutcome = outcome
    if runningTurn?.id == id { runningTurn = nil }
    fastUntil = clock().addingTimeInterval(Self.fastPollWindow)
  }

  public var isTrackingTurn: Bool { trackedTurnID != nil }

  private func clearSubmitted(_ submitted: String) {
    draft = Self.remainingDraft(current: draft, submitted: submitted)
    if draft.isEmpty { askAgent = false }
  }

  public func send() async {
    let submitted = draft
    let text = submitted.trimmingCharacters(in: .whitespacesAndNewlines)
    guard canSend, let threadID, let executable else { return }
    let ask = ChannelComposer.asksAgent(
      text: text, agentSlug: channel?.agentSlug, askToggle: askAgent && askBlockedReason == nil)
    let gen = generation
    let seqBeforeSend = max(fetchedTo, messages.last?.seq ?? 0)
    sendingThreadIDs.insert(threadID)
    actionError = nil
    possibleDuplicateText = nil
    defer { sendingThreadIDs.remove(threadID) }
    let isHere: @MainActor () -> Bool = { [weak self] in
      guard let self else { return false }
      return gen == self.generation && self.threadID == threadID
    }
    let viaFile = await probe.availability(.channelPostFile, executable: executable, cli: cli) == .available
    do {
      let result = try await cli.postChannelMessage(
        executable: executable, threadID: threadID, text: text, ask: ask, viaFile: viaFile)
      guard isHere() else { return settleAway(threadID, submitted: submitted, note: nil) }
      clearSubmitted(submitted)
      if let message = result.message { merge([message]) }
      if let turn = result.turn { track(turn) }
      fastUntil = clock().addingTimeInterval(Self.fastPollWindow)
      restartPolling()
    } catch is CancellationError {
      return
    } catch let refusal as ChannelPostRefusal {
      let note = Vocabulary.channelsPostedBut(reason: ChannelText.reason(refusal.code))
      guard isHere() else { return settleAway(threadID, submitted: submitted, note: note) }
      merge([refusal.stored])
      clearSubmitted(submitted)
      actionError = note
      fastUntil = clock().addingTimeInterval(Self.fastPollWindow)
      await poll()
      restartPolling()
    } catch {
      let definite: String?
      if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
        onAuthenticationFailure?(error)
        definite = Vocabulary.channelsSendFailed
      } else if Self.isLocalRefusal(error) {
        definite = Vocabulary.channelsSendFailed
      } else if case .typed(let code, _) = error as? AgnesCLIError,
        let known = ChannelText.knownReason(code)
      {
        definite = Vocabulary.channelsNotPosted(reason: known)
      } else {
        definite = nil
      }
      guard isHere() else {
        return settleAway(threadID, submitted: nil, note: definite ?? Vocabulary.channelsMayHavePosted)
      }
      if let definite {
        actionError = definite
        return
      }
      await resolveUncertainPost(
        text: text, submitted: submitted, after: seqBeforeSend, executable: executable,
        generation: gen)
    }
  }

  private func settleAway(_ threadID: String, submitted: String?, note: String?) {
    if let submitted, var stored = drafts[threadID] {
      stored.text = Self.remainingDraft(current: stored.text, submitted: submitted)
      drafts[threadID] = stored.text.isEmpty ? nil : stored
    }
    if let note { threadNotes[threadID] = note }
  }

  private func stashDraft() {
    guard let threadID else { return }
    if let actionError { threadNotes[threadID] = actionError }
    if draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
      drafts[threadID] = nil
    } else {
      drafts[threadID] = StoredDraft(
        text: draft, ask: askAgent, possibleDuplicate: showsPossibleDuplicate ? possibleDuplicateText : nil)
    }
  }

  private func finishPoll(generation gen: Int) {
    guard gen == generation else { return }
    isPolling = false
    guard pollRequested else { return }
    pollRequested = false
    guard canPoll else { return }
    immediatePollTask = Task { [weak self] in await self?.poll() }
  }

  public func discardDraft() {
    guard showsPossibleDuplicate, let submitted = possibleDuplicateText else { return }
    clearSubmitted(submitted)
    possibleDuplicateText = nil
  }

  private func resolveUncertainPost(
    text: String, submitted: String, after seq: Int, executable: URL, generation gen: Int
  ) async {
    try? await fetchNew(executable: executable, generation: gen)
    guard gen == generation else { return }
    let viewer = channel?.viewerUserID
    let landed = messages.contains {
      $0.seq > seq && $0.authorKind == .person && viewer != nil && $0.authorUserID == viewer
        && $0.body == text
    }
    if landed {
      actionError = nil
      possibleDuplicateText = submitted
      fastUntil = clock().addingTimeInterval(Self.fastPollWindow)
      restartPolling()
    } else {
      actionError = Vocabulary.channelsMayHavePosted
    }
  }

  public func stopRunningTurn() async {
    guard let turn = runningTurn, let executable, !isStopping else { return }
    let gen = generation
    isStopping = true
    defer { if gen == generation { isStopping = false } }
    do {
      let stopped = try await cli.channelTurn(executable: executable, turnID: turn.id, stop: true)
      guard gen == generation else { return }
      if trackedTurnID == turn.id {
        finishTracking(ChannelTurnOutcome.ended(stopped))
      } else if stopped.status != .running {
        runningTurn = nil
      }
      await poll()
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation else { return }
      if !handleLock(error) { actionError = Vocabulary.channelsStopFailed }
    }
  }

  public func createTopic(title: String) async -> Bool {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty, let channelID, let executable, lockedReason == nil else { return false }
    let gen = generation
    topicError = nil
    do {
      let thread = try await cli.createChannelThread(
        executable: executable, channelID: channelID, title: trimmed)
      guard gen == generation else { return false }
      openThreads.insert(thread, at: 0)
      await selectThread(thread.id)
      await refreshListing()
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard gen == generation else { return false }
      if handleLock(error) { return false }
      if case .typed(let code, _) = error as? AgnesCLIError, let known = ChannelText.knownReason(code) {
        topicError = known
      } else {
        topicError = Vocabulary.channelsStartFailed
      }
      return false
    }
  }

  public func setSelectedThreadDone(_ done: Bool) async {
    guard let threadID, let executable, lockedReason == nil else { return }
    let gen = generation
    actionError = nil
    do {
      let updated = try await cli.setChannelThreadClosed(
        executable: executable, threadID: threadID, closed: done)
      guard gen == generation, self.threadID == threadID else { return }
      threadClosed = updated.isClosed
      currentThread = updated
      if updated.isClosed {
        openThreads.removeAll { $0.id == threadID }
        doneThreads = (doneThreads ?? []).filter { $0.id != threadID } + [updated]
      } else {
        doneThreads?.removeAll { $0.id == threadID }
        openThreads.insert(updated, at: 0)
      }
      await refreshListing()
    } catch is CancellationError {
      return
    } catch {
      guard gen == generation else { return }
      if handleLock(error) { return }
      if case .typed(let code, _) = error as? AgnesCLIError, let known = ChannelText.knownReason(code) {
        actionError = known
      } else {
        actionError = Vocabulary.channelsChangeFailed
      }
    }
  }

  public func reportNewestVisible(seq: Int) {
    let newest = messages.last?.seq ?? 0
    seenThrough = max(seenThrough, min(seq, newest))
    evaluateReadAck()
  }

  public func setWindowKey(_ key: Bool) {
    isWindowKey = key
    evaluateReadAck()
  }

  private var canPoll: Bool { isVisible && isAppActive }

  public func setAppActive(_ active: Bool) {
    guard isAppActive != active else { return }
    isAppActive = active
    guard isVisible, !needsReload else { return }
    if active {
      resumePolling()
    } else {
      stopPolling()
    }
  }

  private func resumePolling() {
    restartPolling()
    guard canPoll else { return }
    immediatePollTask = Task { [weak self] in await self?.poll() }
  }

  public func setVisible(_ visible: Bool) {
    guard isVisible != visible else { return }
    isVisible = visible
    if visible {
      if needsReload, let channelID {
        _ = scheduleReload(channelID: channelID)
        return
      }
      resumePolling()
    } else {
      visit += 1
      stopPolling()
      seenThrough = 0
      leave()
    }
  }

  private func leave() {
    guard channelID != nil, !needsReload else { return }
    reloadTask?.cancel()
    reloadTask = nil
    resumeThreadID = threadID
    resetThread()
    clearMembers()
    channel = nil
    openThreads = []
    doneThreads = nil
    hasLoadedThreads = false
    isLoading = false
    needsReload = true
  }

  func evaluateReadAck() {
    guard isWindowKey, isVisible, lockedReason == nil, !isAcknowledging, let threadID, let channelID,
      let executable,
      let target = ChannelReadAck.target(
        displayedSeqs: messages.map(\.seq), readSeq: max(readSeq, acknowledgedSeq),
        seenThrough: seenThrough)
    else { return }
    let gen = generation
    let previous = acknowledgedSeq
    acknowledgedSeq = target
    isAcknowledging = true
    Task { [weak self] in
      guard let self else { return }
      do {
        let result = try await self.cli.markChannelThreadRead(
          executable: executable, threadID: threadID, seq: target)
        guard gen == self.generation else { return }
        self.isAcknowledging = false
        self.readSeq = max(self.readSeq, result.readSeq)
        let delta = self.updateUnread(threadID: threadID, unread: result.unread)
        self.onReadChanged?(channelID, delta)
        self.evaluateReadAck()
      } catch {
        guard gen == self.generation else { return }
        self.isAcknowledging = false
        self.acknowledgedSeq = previous
      }
    }
  }

  private func updateUnread(threadID: String, unread: Int) -> Int {
    var delta = 0
    if let index = openThreads.firstIndex(where: { $0.id == threadID }) {
      delta = max(openThreads[index].unread - unread, 0)
      openThreads[index].unread = unread
      openThreads[index].readSeq = readSeq
    }
    if let index = doneThreads?.firstIndex(where: { $0.id == threadID }) {
      doneThreads?[index].unread = unread
    }
    return delta
  }

  private func nextPollDelay() -> TimeInterval {
    let fast =
      trackedTurnID != nil || runningTurn != nil || (fastUntil.map { clock() < $0 } ?? false)
    let base = fast ? Self.activePollInterval : Self.idlePollInterval
    guard pollFailures > 0 else { return base }
    return base * min(pow(2, Double(pollFailures)), Self.maxBackoffFactor)
  }

  private func restartPolling() {
    stopPolling()
    guard canPoll, threadID != nil, lockedReason == nil, executable != nil else { return }
    let gen = generation
    pollTask = Task { [weak self] in
      while !Task.isCancelled {
        guard let delay = self?.nextPollDelay(), let scheduler = self?.scheduler else { return }
        await scheduler.sleep(delay)
        guard !Task.isCancelled, let self, self.canPoll, gen == self.generation else { return }
        await self.poll()
      }
    }
  }

  private func stopPolling() {
    immediatePollTask?.cancel()
    immediatePollTask = nil
    pollTask?.cancel()
    pollTask = nil
  }

  @discardableResult
  private func handleLock(_ error: Error) -> Bool {
    guard case .typed(let code, _) = error as? AgnesCLIError, ChannelText.lockingCodes.contains(code)
    else { return false }
    lockedReason = ChannelText.reason(code)
    stopPolling()
    clearMembers()
    messages = []
    answerBlocks = [:]
    runningTurn = nil
    trackedTurnID = nil
    openThreads = []
    doneThreads = nil
    currentThread = nil
    return true
  }

  private func resetThread() {
    stashDraft()
    generation += 1
    stopPolling()
    threadID = nil
    currentThread = nil
    messages = []
    answerBlocks = [:]
    threadClosed = false
    readSeq = 0
    fetchedTo = 0
    runningTurn = nil
    turnOutcome = nil
    trackedTurnID = nil
    trackedSince = nil
    turnStatusFailures = 0
    pollFailures = 0
    fastUntil = nil
    seenThrough = 0
    acknowledgedSeq = 0
    isAcknowledging = false
    isPolling = false
    pollRequested = false
    possibleDuplicateText = nil
    threadLoadError = nil
    isStopping = false
    isLoadingEarlier = false
    showsRefreshNotice = false
    actionError = nil
    draft = ""
    askAgent = false
  }

  private func resetChannel() {
    resetThread()
    clearMembers()
    channelID = nil
    channel = nil
    openThreads = []
    doneThreads = nil
    showsDoneThreads = false
    hasLoadedThreads = false
    listingError = nil
    lockedReason = nil
    topicError = nil
    isLoading = false
    needsReload = false
    resumeThreadID = nil
  }

  public func invalidate() {
    reloadTask?.cancel()
    reloadTask = nil
    resetChannel()
    drafts = [:]
    threadNotes = [:]
    sendingThreadIDs = []
    executable = nil
  }
}
