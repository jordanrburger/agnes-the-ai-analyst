import Foundation

/// The clock `RefreshCoordinator`'s timer sleeps against — a protocol so a
/// test can drive ticks on demand instead of waiting on the wall clock.
public protocol RefreshScheduling: Sendable {
  func sleep(_ seconds: TimeInterval) async
}

/// The production clock: a real `Task.sleep`.
public struct SystemRefreshScheduler: RefreshScheduling {
  public init() {}
  public func sleep(_ seconds: TimeInterval) async {
    try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
  }
}

/// Spec 3.9's rules in one place: what refreshes, when, and what a workspace
/// change invalidates first. Owning them here keeps four screens from each
/// inventing their own timer, and is what lets the currently open
/// conversation be reconciled against a fresh listing regardless of which
/// destination happens to be on screen.
@MainActor
public final class RefreshCoordinator: ObservableObject {
  public enum Reason: Equatable {
    case foreground
    case timer
    case mutation
    case workspaceChanged
  }

  /// Spec 3.9: "on a timer while visible (interval a named constant,
  /// default 60 s)".
  public static let visibleRefreshInterval: TimeInterval = 60

  private let account: AccountModel
  private let library: LibraryBrowseModel
  private let agents: AgentsBrowseModel
  private let chats: ChatsBrowseModel
  private let dashboard: ChatDashboardModel
  private let chat: ChatModel
  private let agentConversations: AgentConversationsModel?
  private let inbox: InboxModel?
  private let artifacts: ArtifactsModel?
  private let channels: ChannelsModel?
  private let channel: ChannelModel?
  /// The rail search's owner. Optional only so a test that does not care
  /// about search can leave it out; production always passes it.
  private let app: AppModel?
  /// Once quitting began, no sweep may start and the timer stops.
  private let processes: CLIProcessRegistry
  private let scheduler: any RefreshScheduling
  private let log: CLIInvocationLog
  private var announcedWorkspace: WorkspaceKey?
  private var timerTask: Task<Void, Never>?
  /// The last executable any `refreshAll` was given — what a mutation fired
  /// from a screen's own callback (which knows nothing about the current
  /// executable) refreshes against.
  private var lastExecutable: URL?
  /// The `executableProvider` from the most recent `startTimer` call,
  /// stored even when that call's own signed-out guard turned it into a
  /// no-op — `ContentView`'s launch `.task` calls `startTimer`
  /// unconditionally, so this is populated from app launch onward. What
  /// `onSignedIn` (below) restarts the timer with, so an in-app sign-in
  /// resumes the same cadence a later app-activation would have used,
  /// without needing its own copy of that closure.
  private var lastExecutableProvider: (@MainActor () -> URL?)?

  /// `refreshAll` no longer runs unboundedly concurrently with itself.
  /// One sweep in flight, at most one more reason recorded as pending
  /// (merged with any earlier one by breadth) — the same shape
  /// `ChatModel.transition(_:)` already uses with
  /// `pendingTransition`/`transitionTask`.
  private var sweepTask: Task<Void, Never>?
  private var pendingSweep: (reason: Reason, executable: URL?)?

  /// Whether the app is currently active/visible — `ContentView`'s
  /// become-active/resign-active/miniaturize/deminiaturize handlers report
  /// it here via `setVisible(_:)` instead of each one separately deciding
  /// whether to start or stop the timer. `startTimer` checks this
  /// explicitly, so a caller that starts the timer for an unrelated reason
  /// (`onSignedIn`, below) cannot accidentally start a loop that keeps
  /// ticking while the window is backgrounded or minimized — the guard
  /// lives with the timer, not with every call site that might invoke it.
  private var isVisible = true

  /// Updates the visible/active flag `startTimer` guards on, and stops an
  /// already-running timer the moment visibility is lost (mirrors the
  /// signed-out guard's own immediate-stop behavior in `attach()`).
  public func setVisible(_ visible: Bool) {
    isVisible = visible
    if !visible {
      stopTimer()
    }
  }

  /// Test seam: the reason a not-yet-started sweep will run with next, if
  /// one has been recorded while another sweep is in flight.
  var pendingSweepReasonForTesting: Reason? { pendingSweep?.reason }

  /// Test seam: called with the reason of every sweep that actually runs
  /// (i.e. every one a coalesced caller's request was not merely absorbed
  /// into) — lets a test observe exactly how many sweeps a burst of calls
  /// produced without inferring it from CLI call counts.
  var onSweepForTesting: (@MainActor (Reason) -> Void)?

  // Internal, not public: `AppModel` is an internal type.
  init(
    account: AccountModel, library: LibraryBrowseModel, agents: AgentsBrowseModel,
    chats: ChatsBrowseModel, dashboard: ChatDashboardModel, chat: ChatModel,
    app: AppModel? = nil,
    agentConversations: AgentConversationsModel? = nil,
    inbox: InboxModel? = nil,
    artifacts: ArtifactsModel? = nil,
    channels: ChannelsModel? = nil,
    channel: ChannelModel? = nil,
    processes: CLIProcessRegistry = .shared,
    scheduler: any RefreshScheduling = SystemRefreshScheduler(),
    log: CLIInvocationLog = .shared
  ) {
    self.log = log
    self.app = app
    self.processes = processes
    self.account = account
    self.library = library
    self.agents = agents
    self.chats = chats
    self.dashboard = dashboard
    self.chat = chat
    self.agentConversations = agentConversations
    self.inbox = inbox
    self.artifacts = artifacts
    self.channels = channels
    self.channel = channel
    self.scheduler = scheduler
  }

  /// Subscribes to every callback spec 3.9 depends on.
  ///
  /// A workspace change invalidates every cache IMMEDIATELY,
  /// synchronously, in this handler — never merely a flag consumed by
  /// some later `refreshAll` call, which left old-workspace data visible
  /// for a full sweep (and, if that sweep raced the switch, let a fresh
  /// new-workspace fetch land only to be overwritten by the NEXT sweep's
  /// drop).
  ///
  /// A Library membership mutation refreshes only the Library and the
  /// dashboard's suggestions (spec 3.9 asks for exactly this, not the
  /// six-command sweep every other reason runs).
  ///
  /// A delete on the Chats page is the desktop's OWN action — reconciled
  /// silently via `reconcileLocallyDeletedConversation`, never through
  /// the "deleted on the web" path. A rename only ever updates a row
  /// `chat.conversations` already has — an archived row renamed from the
  /// Chats page's archived filter must not appear, newly inserted, at the
  /// top of the rail's active list.
  public func attach() {
    // The quit stops the timer synchronously, before its next tick could
    // start a sweep of six CLI commands.
    processes.onTerminating { [weak self] in
      self?.stopTimer()
      self?.cancelOwnedLoads()
    }
    account.onWorkspaceChanged = { [weak self] key in
      guard let self else { return }
      if self.announcedWorkspace != nil { self.log.clear() }
      self.announcedWorkspace = key
      self.invalidateCaches()
    }
    // Sign-out is tied to the ACCOUNT's own state, not to any view's
    // appear/disappear — `ContentView` never disappears for the signed-out
    // state (it is swapped in inside the same body), so nothing else would
    // ever stop this timer.
    account.onSignedOut = { [weak self] in
      self?.stopTimer()
    }
    // The counterpart — nothing else restarts the timer after an in-app
    // sign-in that never cost the window focus (no
    // `didBecomeActiveNotification` follows a sign-in completed without
    // ever leaving the app), so the 60 s cadence could stay off for the
    // rest of the session. Reuses whichever `executableProvider` the most
    // recent `startTimer` call was given (populated from app launch onward
    // — `ContentView`'s launch `.task` calls `startTimer` unconditionally),
    // falling back to `lastExecutable` for the vanishingly unlikely case
    // `startTimer` was never called at all.
    //
    // A sign-in also runs one sweep at once, coalesced through `refreshAll`:
    // the workspace change it announces has just emptied the rail, and
    // without this the conversations would only appear on the timer's next
    // tick, up to a minute later.
    account.onSignedIn = { [weak self] in
      guard let self else { return }
      let provider = self.lastExecutableProvider ?? { [weak self] in self?.lastExecutable }
      self.startTimer(executableProvider: provider)
      Task { await self.refreshAll(reason: .foreground, executable: provider()) }
    }
    library.onMembershipChanged = { [weak self] in
      guard let self else { return }
      Task { await self.refreshAll(reason: .mutation, executable: self.lastExecutable) }
    }
    chats.onConversationDeleted = { [weak self] id in
      self?.chat.reconcileLocallyDeletedConversation(id)
    }
    chats.onConversationRenamed = { [weak self] row in
      self?.spliceConversationUpdate(row)
    }
    // Pin/unpin and archive/unarchive from the Chats page used to fire
    // nothing at all, so the rail's Pinned/Recent sections (which read this
    // exact array) went stale until the next timer tick — the same wiring
    // `onConversationRenamed` already gets.
    chats.onConversationPinnedOrArchived = { [weak self] row in
      self?.spliceConversationUpdate(row)
    }
    chat.onTurnFinished = { [weak self] in
      guard let self else { return }
      Task { await self.refreshAgentSurfaces(respectingBackoff: false) }
    }
    chat.onReadAckCandidate = { [weak self] sessionID, seq in
      self?.acknowledge(sessionID: sessionID, seq: seq)
    }
    agentConversations?.onRowsChanged = { [weak self] in
      self?.reconcileOpenConversation()
    }
    channel?.onReadChanged = { [weak self] channelID, delta in
      guard let self, let channels = self.channels else { return }
      let executable = self.currentExecutable
      Task { await channels.markRead(channelID: channelID, threadUnreadDelta: delta, executable: executable) }
    }
  }

  private var currentExecutable: URL? { app?.executableURL ?? lastExecutable }

  public func refreshAgentSurfaces(respectingBackoff: Bool) async {
    guard !processes.isTerminating, account.state != .signedOut,
      let executable = currentExecutable
    else { return }
    var loads: [Task<Void, Never>] = []
    let conversationsState = account.identity?.features.state(.canAgentConversations) ?? .unknown
    if conversationsState != .off, let agentConversations {
      loads.append(
        Task {
          await agentConversations.refresh(
            executable: executable, respectingBackoff: respectingBackoff,
            capability: conversationsState)
        })
    }
    if account.identity?.features.state(.canNotifications) == .on, let inbox {
      loads.append(
        Task {
          await inbox.refreshCounts(executable: executable, respectingBackoff: respectingBackoff)
          if self.app?.selectedDestination == .inbox, inbox.loadedSections.contains(inbox.section) {
            await inbox.load(inbox.section, executable: executable)
          }
        })
    }
    loads.append(
      Task { await self.refreshChannels(executable: executable, respectingBackoff: respectingBackoff) })
    for load in loads { await load.value }
  }

  private func refreshChannels(executable: URL, respectingBackoff: Bool) async {
    guard let channels else { return }
    let state = account.identity?.features.state(.canChatChannels) ?? .unknown
    await channels.refresh(
      executable: executable, respectingBackoff: respectingBackoff, capability: state)
    if app?.selectedDestination == .channel, let channel {
      await channel.refreshListing()
    }
  }

  private func acknowledge(sessionID: String, seq: Int) {
    guard let agentConversations, let executable = currentExecutable else {
      chat.readAckFailed(sessionID: sessionID, seq: seq)
      return
    }
    Task { [weak self] in
      let acknowledged = await agentConversations.acknowledge(
        sessionID: sessionID, seq: seq, executable: executable)
      if !acknowledged { self?.chat.readAckFailed(sessionID: sessionID, seq: seq) }
    }
  }

  private func reconcileOpenConversation() {
    guard let agentConversations, let sessionID = chat.sessionInfo?.sessionID else { return }
    chat.evaluateReadAck()
    guard let railSeq = agentConversations.agentPostSeq(forSession: sessionID) else { return }
    Task { await chat.reconcileWatermark(sessionID: sessionID, railSeq: railSeq) }
  }

  /// Merges a mutation's real, minimal server row (see
  /// `ConversationRow.merging(_:)`) into `chat.conversations` in place,
  /// then reconciles the currently open conversation against it. Shared by
  /// every `ChatsBrowseModel` mutation callback so a future one (there are
  /// only four verbs total) gets this splicing for free instead of a fifth
  /// copy of the same three lines.
  private func spliceConversationUpdate(_ row: ConversationRow) {
    guard let index = chat.conversations.firstIndex(where: { $0.id == row.id }) else { return }
    var updated = chat.conversations
    updated[index] = updated[index].merging(row)
    chat.conversations = updated
    chat.reconcileSelectedConversation(with: updated, listedAt: nil)
  }

  /// Starts the visible-while-active timer. Always stops any previous loop
  /// first, so calling this twice leaves exactly one loop running, never
  /// two. `executableProvider` is read AGAIN on every tick rather than
  /// captured once — a Settings CLI-path change while the timer is running
  /// must not leave it refreshing against a binary that is no longer the
  /// one selected.
  public func startTimer(executableProvider: @escaping @MainActor () -> URL?) {
    lastExecutableProvider = executableProvider
    stopTimer()
    // A signed-out app must never even START the loop — every sweep it would
    // run fails authentication. `attach()`'s `onSignedOut` handler stops an
    // ALREADY-running loop the moment sign-out happens; this guard is what
    // also keeps `ContentView`'s own launch `.task` (which calls this
    // unconditionally) from starting one in the first place when the
    // credential is already missing at launch. An explicit guard here, not
    // just at every call site — `onSignedIn` (below) calls this too, and must
    // not start a loop the app is not currently visible for.
    guard account.state != .signedOut, isVisible, !processes.isTerminating else { return }
    timerTask = Task { [weak self] in
      while !Task.isCancelled {
        guard let self else { return }
        await self.scheduler.sleep(Self.visibleRefreshInterval)
        guard !Task.isCancelled else { return }
        await self.refreshAll(reason: .timer, executable: executableProvider())
      }
    }
  }

  /// Stops the timer; called whenever the window is no longer visible
  /// (the app resigning active, or the main window minimizing) or the
  /// user is signed out. No `NSWindow.occlusionState` observer exists, so
  /// an occluded-but-not-minimized window (fully covered by another app)
  /// does not stop this timer today.
  public func stopTimer() {
    timerTask?.cancel()
    timerTask = nil
  }

  public func cancelOwnedLoads() {
    library.cancelLoads()
    agents.cancelLoads()
    chats.cancelLoads()
    dashboard.cancelLoads()
    agentConversations?.cancelLoads()
    inbox?.cancelLoads()
    artifacts?.cancelLoads()
    channels?.cancelLoads()
    channel?.setVisible(false)
  }

  /// Drops every cached list — the chat directory included, not just
  /// Library/Agents/Chats/the dashboard.
  public func invalidateCaches() {
    app?.invalidateWorkspace()
    library.invalidate()
    agents.invalidate()
    chats.invalidate()
    dashboard.invalidate()
    agentConversations?.invalidate()
    inbox?.invalidate()
    artifacts?.invalidate()
    channels?.invalidate()
    channel?.invalidate()
    if app?.selectedDestination == .channel { app?.selectedDestination = .chat }
    chat.invalidateWorkspace()
  }

  /// Spec 3.9's one refresh path. Coalesces: a call while a sweep is
  /// already running records its `reason`/`executable` as pending (merged
  /// with any earlier one by breadth, below) and returns once that pending
  /// sweep — not just the one already in flight — has actually run, so
  /// `await coordinator.refreshAll(...)` never returns before ITS OWN
  /// request has been honoured.
  ///
  /// Pending requests merge by breadth, not recency: a later `.mutation`
  /// (Library and suggestions only) never narrows a full sweep already
  /// queued, while a later full request widens a queued mutation. The
  /// newest executable is always kept.
  public func refreshAll(reason: Reason, executable: URL?) async {
    guard !processes.isTerminating else { return }
    if let pending = pendingSweep, Self.breadth(pending.reason) > Self.breadth(reason) {
      pendingSweep = (pending.reason, executable ?? pending.executable)
    } else {
      pendingSweep = (reason, executable)
    }
    if let running = sweepTask {
      await running.value
      return
    }
    let task = Task { @MainActor in
      defer { sweepTask = nil }
      while let next = pendingSweep {
        pendingSweep = nil
        await self.runSweep(reason: next.reason, executable: next.executable)
      }
    }
    sweepTask = task
    await task.value
  }

  /// How much a sweep refreshes: a workspace change also drops every cache
  /// first, a mutation refreshes Library and suggestions only.
  private static func breadth(_ reason: Reason) -> Int {
    switch reason {
    case .mutation: 0
    case .foreground, .timer: 1
    case .workspaceChanged: 2
    }
  }

  private func runSweep(reason: Reason, executable: URL?) async {
    // A sweep already queued when quitting began must not start either.
    guard !processes.isTerminating else { return }
    if reason == .workspaceChanged {
      // Idempotent with the immediate drop in `attach()`'s handler — this
      // covers a caller that invokes `refreshAll(reason: .workspaceChanged)`
      // directly (as this file's own tests do) without going through
      // `AccountModel.onWorkspaceChanged` first. Runs even while signed
      // out (the guard below is next): dropping a cache is harmless, and
      // sign-out itself routes through this same reason via
      // `announceWorkspaceIfChanged(nil)`.
      invalidateCaches()
    }
    // A signed-out sweep would just run six commands that all fail
    // authentication — never actually reached in practice since
    // `attach()`'s `onSignedOut` handler stops the timer and `startTimer`
    // itself refuses to start one, but this is the backstop for any other
    // caller of `refreshAll` (a `didBecomeActiveNotification`, say, that
    // fires between sign-out and the window closing).
    guard account.state != .signedOut else { return }
    onSweepForTesting?(reason)
    guard let executable else { return }
    lastExecutable = executable

    if reason == .mutation {
      // "a mutation triggers only the affected refreshes" — Library's
      // own counts and the suggestions a Library change can affect,
      // never the rail/agents/chats sweep.
      await library.refresh(executable: executable)
      await dashboard.refresh(executable: executable)
      return
    }

    await account.refresh(executable: executable)
    let loadsAgents = AppModel.Destination.agents.isVisible(for: account.identity)
    var loads: [Task<Void, Never>] = [
      Task {
        await self.chat.refreshConversations()
        let ticket = self.chat.selectionTicket
        if let rows = await self.chat.fetchAllConversationsForReconciliation(
          executable: executable)
        {
          self.chat.reconcileSelectedConversation(with: rows, listedAt: ticket)
        }
      },
      Task { await self.chat.refreshAgentCards() },
      Task { await self.dashboard.refreshSharingInFlight(executable: executable) },
      Task { await self.library.refreshSharingInFlight(executable: executable) },
      Task { await self.chats.refreshSharingInFlight(executable: executable) },
    ]
    if loadsAgents {
      loads.append(Task { await self.agents.refreshSharingInFlight(executable: executable) })
    }
    loads.append(Task { await self.refreshAgentSurfaces(respectingBackoff: reason == .timer) })
    loads.append(Task { await self.refreshArtifacts(executable: executable) })
    for load in loads { await load.value }
  }

  private func refreshArtifacts(executable: URL) async {
    guard let artifacts, account.identity?.features.state(.canArtifacts) == .on else { return }
    await artifacts.probeAvailability(executable: executable)
    if app?.selectedDestination == .artifacts, artifacts.hasLoaded {
      await artifacts.refreshSharingInFlight(executable: executable)
    }
  }
}
