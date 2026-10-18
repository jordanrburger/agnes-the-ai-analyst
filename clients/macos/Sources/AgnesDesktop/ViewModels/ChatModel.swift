import Foundation

/// The executable-locator failure: a single, already-final user-facing
/// message. `ExpressibleByStringLiteral` so every `.failure("...")` call site
/// (in `defaultExecutableLocator` and in tests) keeps compiling verbatim —
/// this replaces a module-wide `extension String: Error`, which made
/// `throw "any literal"` legal everywhere in `AgnesDesktop` just to satisfy
/// this one call site, and was a retroactive conformance on a stdlib type
/// this module does not own.
public struct ExecutableLocationError: Error, Equatable, Sendable, ExpressibleByStringInterpolation {
  public let message: String
  public init(stringLiteral value: String) { self.message = value }
  // `ExpressibleByStringLiteral` alone does not cover an interpolated
  // literal (`"...: \(raw)"`, used below) — that needs the interpolation
  // refinement too.
  public init(stringInterpolation: DefaultStringInterpolation) {
    self.message = String(stringInterpolation: stringInterpolation)
  }
  public init(_ message: String) { self.message = message }
}

/// The chat screen's whole state.
///
/// Everything here outlives the CLI process it came from: a conversation's
/// transcript, its draft, its uncertainty marker, its last fatal and the tail
/// of its stderr are the evidence a user needs precisely when the process is
/// gone. The transport is replaceable; this is not.
@MainActor
public final class ChatModel: ObservableObject {
  // Retained, process-independent state.
  @Published public var conversations: [ConversationRow] = []
  @Published public var agents: [AgentRow] = []
  /// `AgentCard` (not `AgentRow`) carries `ownership`, which is what lets
  /// the composer's agent selector (Task 7) know which agent is the
  /// account's default — `AgentRow` cannot express that.
  @Published public internal(set) var agentCards: [AgentCard] = []
  @Published public internal(set) var agentCardsError: String?
  @Published public internal(set) var agentCardsLoaded = false
  let agentCardsLoad = OwnedLoad<Int>()
  @Published public private(set) var selectedConversationID: String? {
    didSet { if oldValue != selectedConversationID { selectionTicket &+= 1 } }
  }
  public private(set) var selectionTicket: UInt64 = 0
  private let featureProbe = CLIFeatureProbe()
  private(set) var agentThreadIDs: Set<String> = []
  private var agentThreadLaunchKeys: Set<String> = []
  @Published public private(set) var states: [String: ConversationState] = [:]

  // Live-connection state.
  @Published public private(set) var turn: TurnState = .idle {
    didSet {
      if !turn.isActive {
        turnStartedAt = nil
      } else if !oldValue.isActive || turnStartedAt == nil {
        turnStartedAt = Date()
      }
    }
  }
  @Published public private(set) var turnStartedAt: Date?

  public var awaitsTurnOutput: Bool {
    ToolSteps.awaitsOutput(currentState.items, turnActive: turn.isActive)
  }
  // `internal(set)`, not `private(set)`: `ChatModelDirectory.swift` (Task 6)
  // reserves the upload/history slots, and `private` means file scope.
  @Published public internal(set) var pending = PendingCommands()
  @Published public private(set) var isConnected = false
  @Published public private(set) var isTransitioning = false
  @Published public private(set) var connectionError: String?
  @Published public private(set) var sessionInfo: ChatSessionInfo?
  // `internal(set)` for the same reason as `pending` above: `ChatModelDirectory.swift`
  // (Task 6), in another file, writes it. Split in two: `conversations` and `agents`
  // are refreshed independently, and sharing one field let a successful agents refresh
  // erase a sessions-refresh failure the user still needed to see.
  @Published public internal(set) var conversationsError: String?
  @Published public internal(set) var agentsError: String?
  @Published public var isAgentPickerPresented = false

  /// The ops the connected CLI reports in HELLO (spec 8). A surface whose op
  /// is absent renders #2488's behaviour plus a named notice, never a
  /// half-working control.
  public enum ChatCapability: String, Sendable {
    case approve
    case answer
    case artifacts
  }

  @Published public private(set) var capabilities: Set<String> = []
  @Published public internal(set) var sessionFiles: [ConversationFile] = []
  /// The conversation `sessionFiles` was listed for. A download targets
  /// this id — never whatever session is live when the click lands — and
  /// is refused if it is no longer the open one.
  @Published public internal(set) var sessionFilesConversationID: String?
  /// `SessionFilesResponse.truncated` — the CLI's own human renderer
  /// prints "listing truncated — not every file is shown" for this; the
  /// Files drawer says the same rather than reading a truncated listing
  /// as complete.
  @Published public internal(set) var sessionFilesTruncated = false
  @Published public internal(set) var filesError: String?
  @Published public internal(set) var isCopyingTranscript = false
  /// Gates the trust line (spec 3.9): only a refresh that actually succeeded
  /// entitles the screen to claim "Always in sync". Written by
  /// `ChatModelDirectory.swift`'s `refreshConversations()`.
  @Published public internal(set) var lastRefreshSucceeded = false
  @Published public internal(set) var hasListedConversations = false
  /// Set when the currently open conversation disappeared from a refreshed
  /// listing (spec 3.9: renamed/archived/deleted on the web). Cleared
  /// whenever a conversation is (re)selected — `launch(_:)` resets it for
  /// every transition, including the empty `.none` state.
  @Published public private(set) var deletedElsewhereNotice: String?

  public private(set) var connectionGeneration = 0
  /// `conversations`/`agents` are retained, process-independent state, so
  /// they must not be invalidated by `connectionGeneration` — a conversation
  /// switch would then silently discard (and never re-issue) a listing that
  /// was already in flight. This counter is bumped once per transition
  /// instead (`launch()`), and a listing crossed by it is re-issued exactly
  /// once rather than lost.
  public private(set) var directoryEpoch = 0
  /// Bumped only by `invalidateWorkspace()`. Async teardown work (retention
  /// capture, abandonment notes, a queued transition) stamps it before
  /// suspending and writes nothing if it moved, so the previous workspace's
  /// child can never write into the new one.
  public private(set) var workspaceEpoch = 0
  public private(set) var appliedRecordCount = 0
  public private(set) var lastLaunch: ChatLaunch?

  /// Overridable so the watchdog test does not wait 30 s.
  public var malformedWatchdogSeconds: TimeInterval = 30

  /// One instance for the model's whole life, shared by every `ChatView` that
  /// observes it. `ChatView` used to allocate its own `ChatMarkdownCache()` in
  /// a stored property, which SwiftUI's `View` struct re-runs on every body
  /// evaluation — so the cap, the eviction and the whole point of the cache
  /// were dead in production. `ChatModel` already owns transcript identity for
  /// the screen's life, so it owns this too.
  let markdownCache = ChatMarkdownCache()

  let cli: any AgnesCLIProviding
  let executableLocator: () -> Result<URL, ExecutableLocationError>
  private let runnerFactory: @Sendable () -> any ChatSessionRunning
  private let opIDs = ChatOpIDGenerator()

  var controller: ChatSessionController?
  private var openAgentItemID: String?
  /// The current turn's agent bubble id, kept even after `closeOpenItem`
  /// clears `openAgentItemID` — `applyTurnEnd` needs it to attach TURN_END's
  /// own tags (possibly-incomplete, dropped records, a non-finished outcome)
  /// to a bubble that a preceding TEXT_MESSAGE_END already closed. Reset at
  /// the start of every new turn (`send()`) and at the end of every turn
  /// (`applyTurnEnd`), so it never survives into an unrelated later turn.
  private var turnAgentItemID: String?
  private var sealedAgentItemIDs: [String] = []
  private var isShuttingDown = false
  /// Unlike `isShuttingDown` (reset by `disconnect`'s `defer` so
  /// `handleExecutablePathChanged()` can keep using the model afterward), this
  /// never resets once set. `beginTerminating()` latches it synchronously,
  /// before `TerminationCoordinator.beginTermination` does anything else, so a
  /// switch REQUESTED after termination began — but not yet far enough along
  /// to have assigned `transitionTask` — cannot slip past `disconnect()`'s
  /// wait (which only waits for an already-assigned `transitionTask`) and
  /// spawn a child after termination has already replied. See `transition(_:)`
  /// and `launch(_:)`.
  ///
  /// Not `private`: `ChatModelDirectory.swift`, in another file, must refuse
  /// `refreshConversations()`/`refreshAgents()` — and the `Task {}`
  /// `reconcileDisconnection` spawns to call the former — once termination
  /// has begun, or a `CLI_EXIT` arriving in the shutdown gate's own wait
  /// window still spawns an `agnes chat sessions` child that can outlive
  /// `reply(true)`.
  var isTerminating = false
  private var pendingTransition: Transition?
  /// The in-flight coordinator loop, so a coalesced caller can `await` it
  /// directly instead of returning the instant it has merely recorded its
  /// request — see `transition(_:)`.
  private var transitionTask: Task<Void, Never>?
  private var watchdog: Task<Void, Never>?
  /// Why the runner failed the current connection (`.transportFailed`), kept
  /// until the `.processExited` that follows so that record's disconnection
  /// notice names the real cause instead of just an exit status.
  private var transportFailureSummary: String?
  /// In-flight Chat discovery listings (`agnes chat sessions`, `agnes agent
  /// list`), so termination can cancel them and wait for their children.
  var directoryListings: [UUID: Task<Void, Never>] = [:]
  private var sendTexts: [String: String] = [:]
  var cardExpiryTasks: [String: Task<Void, Never>] = [:]
  var acknowledgedSeq: [String: Int] = [:]
  var reconciledRailSeq: [String: Int] = [:]
  var watermarkAttempt: (sessionID: String, railSeq: Int)?
  @Published public internal(set) var snapshotGeneration = 0
  var visibleGeneration: Int?
  public internal(set) var isTranscriptBottomVisible = false
  public internal(set) var isWindowKey = false
  public var onReadAckCandidate: (@MainActor (String, Int) -> Void)?
  public var onTurnFinished: (@MainActor () -> Void)?
  /// Conversation rows this model inserted itself (from SESSION, FATAL or
  /// CLI_EXIT) that no listing has returned yet. Only these survive a
  /// listing that omits them; once a listing includes one it is an ordinary
  /// server row, and a later omission (archived, deleted) removes it.
  var pendingConversationIDs: Set<String> = []

  private enum Transition: Equatable {
    case new(agentSlug: String)
    case agentConversation(agentSlug: String)
    case resume(conversationID: String)
    /// "New chat" lands on the empty chat state rather than immediately
    /// spawning a child for a picked agent — this transition detaches the
    /// current connection exactly like `.new` or `.resume` would, then
    /// selects nothing.
    case none
  }

  public init(
    runnerFactory: @escaping @Sendable () -> any ChatSessionRunning = { ChatSessionRunner() },
    cli: any AgnesCLIProviding = AgnesCLIClient(),
    executableLocator: @escaping () -> Result<URL, ExecutableLocationError> =
      ChatModel.defaultExecutableLocator
  ) {
    self.runnerFactory = runnerFactory
    self.cli = cli
    self.executableLocator = executableLocator
  }

  /// A non-empty invalid override is an error, never a silent
  /// fallthrough to whatever else happens to be on `PATH`.
  ///
  /// `nonisolated`: it touches no actor-isolated state, and the stored
  /// `executableLocator` closure type is deliberately not `@MainActor` (the
  /// coordinator calls it synchronously mid-transition), so the default
  /// value must match that isolation rather than inherit the class's own.
  public nonisolated static func defaultExecutableLocator() -> Result<URL, ExecutableLocationError> {
    let raw = (UserDefaults.standard.string(forKey: "agnesExecutablePath") ?? "")
      .trimmingCharacters(in: .whitespacesAndNewlines)
    if !raw.isEmpty {
      guard FileManager.default.isExecutableFile(atPath: raw) else {
        return .failure("The Agnes CLI path in Settings is not an executable file: \(raw)")
      }
      return .success(URL(fileURLWithPath: raw))
    }
    guard let located = ExecutableLocator.locate(preferredPath: nil) else {
      return .failure("Agnes CLI was not found. Choose its executable in Settings.")
    }
    return .success(located)
  }

  // MARK: - Derived state

  public var conversationKey: String { selectedConversationID ?? "" }

  public var currentState: ConversationState { state(for: conversationKey) }

  public func state(for key: String) -> ConversationState {
    states[key] ?? ConversationState()
  }

  /// The shared part of the command gate: the connection must be alive,
  /// past startup (`isConnected` flips only on `SESSION`, but
  /// `self.controller` is assigned before that — checking `controller !=
  /// nil` alone would admit a command issued mid-startup), not
  /// mid-shutdown, in a sendable session state, and not already fatally
  /// broken. `executionMayContinue` and `isReadOnly` are deliberately
  /// excluded — the uncertainty banner's "Refresh history" action and the
  /// always-allowed cancel must keep working while either is set; `send()`
  /// and `upload()` layer their own extra checks on top of this.
  ///
  /// `isTerminating` is checked alongside `isShuttingDown`: it latches
  /// synchronously when quit begins, while `isShuttingDown` is only set once
  /// the coordinator's `Task` reaches `disconnect` — a command admitted in
  /// between would start a turn the quit never cancels.
  var canIssueCommand: Bool {
    guard controller != nil, isConnected, !isShuttingDown, !isTerminating else { return false }
    guard let session = sessionInfo, session.isSendable else { return false }
    return currentState.lastFatal == nil
  }

  /// Evaluated inside `send()` after the turn is reserved, so a keyboard
  /// shortcut, a suggestion chip and a direct call cannot each pass it.
  public var canSend: Bool {
    if isEmptyChatState { return firstMessageBlockedReason == nil }
    guard canIssueCommand else { return false }
    let state = currentState
    guard !state.isReadOnly, !state.executionMayContinue else { return false }
    guard turn == .idle, pending.cancel == nil, pending.upload == nil else { return false }
    return !state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  /// One named reason `canSend` is currently `false` — `nil` exactly when
  /// `canSend` is `true`. Mirrors `canSend`'s own gate order so the composer
  /// can show *why* Send is disabled instead of a dead control.
  public var sendBlockedReason: String? {
    if isEmptyChatState { return firstMessageBlockedReason }
    guard controller != nil, isConnected, !isShuttingDown, !isTerminating else {
      return SendBlockedReason.notConnected
    }
    guard let session = sessionInfo, session.isSendable else { return SendBlockedReason.sessionNotReady }
    let state = currentState
    if state.lastFatal != nil { return SendBlockedReason.fatal }
    if state.isReadOnly { return SendBlockedReason.readOnly }
    if state.executionMayContinue { return SendBlockedReason.uncertain }
    if turn != .idle { return SendBlockedReason.turnRunning }
    if pending.cancel != nil { return SendBlockedReason.cancelPending }
    if pending.upload != nil { return SendBlockedReason.uploadPending }
    if state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
      return SendBlockedReason.emptyDraft
    }
    return nil
  }

  /// The chat's empty state — after New chat, or before any conversation
  /// was opened — has no connection at all, yet it shows the composer. Send
  /// there starts the conversation (`send()` below).
  var isEmptyChatState: Bool {
    selectedConversationID == nil && controller == nil && !isTerminating
  }

  /// Why a typed first message cannot be sent from the empty state yet;
  /// `nil` when Send may open the default agent with it.
  private var firstMessageBlockedReason: String? {
    if isTransitioning { return ChatGateReason.startingConversation }
    if isDefaultAgentKnownMissing { return ChatGateReason.noDefaultAgent }
    if currentState.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
      return SendBlockedReason.emptyDraft
    }
    return nil
  }

  /// A suggestion chip may only send when a fresh message could be sent; the
  /// draft is about to be replaced (`sendSuggestion` is `setDraft` then
  /// `send()`), so its emptiness is not a gate — everything else `canSend`
  /// checks still applies, reached through the same shared `canIssueCommand`
  /// gate rather than re-typing it.
  public var canSendSuggestions: Bool {
    guard canIssueCommand else { return false }
    let state = currentState
    guard !state.isReadOnly, !state.executionMayContinue else { return false }
    return turn == .idle && pending.cancel == nil && pending.upload == nil
  }

  /// The malformed-record watchdog offers a restart rather than a silent hang.
  public var canOfferRestart: Bool {
    currentState.executionMayContinue && controller != nil
  }

  public func supports(_ capability: ChatCapability) -> Bool {
    capabilities.contains(capability.rawValue)
  }

  public var uploadedFiles: [ConversationFile] { sessionFiles.filter { $0.group == .uploaded } }
  public var generatedFiles: [ConversationFile] { sessionFiles.filter { $0.group == .generated } }
  /// A `group` this build does not recognise — spec §5 requires an unknown
  /// enum value be rendered as its `label`, never dropped.
  public var otherFiles: [ConversationFile] { sessionFiles.filter { $0.group == nil } }

  /// Spec 3.2: without the `artifacts` op the drawer shows only uploaded
  /// files, with this note.
  public var generatedFilesNotice: String? {
    supports(.artifacts) ? nil : Vocabulary.chatGeneratedFilesUnavailable
  }

  /// The text of the most recent user message in the open conversation —
  /// what Ask again re-submits, verbatim.
  public var lastUserMessageText: String? {
    currentState.items.last { $0.kind == .user }?.text
  }

  /// Ask again is offered only for a turn that could safely be re-sent:
  /// idle, sendable, and not read-only/uncertain/fatal (spec 3.2: disabled
  /// while starting, running or uncertain).
  public var canAskAgain: Bool {
    guard canSend || currentState.draft.isEmpty else { return false }
    guard lastUserMessageText != nil else { return false }
    guard turn == .idle, pending.cancel == nil, pending.upload == nil else { return false }
    let state = currentState
    return !state.isReadOnly && !state.executionMayContinue && state.lastFatal == nil
      && canIssueCommand
  }

  /// Re-submits the last user message text exactly, with no attachments.
  ///
  /// A draft the user had already typed (but not yet sent) is restored once
  /// the re-send is issued — `setDraft`/`send()` would otherwise silently
  /// discard it in favour of the resubmitted text.
  public func askAgain() async {
    guard canAskAgain, let text = lastUserMessageText else { return }
    // The draft's TEXT is already pinned against a switch mid-`send()`, but
    // not its DESTINATION: `setDraft(previousDraft)` below writes through
    // `conversationKey`, which reads whatever conversation is CURRENTLY
    // selected — if the user switched conversations while `send()` awaited,
    // the restored draft would land in the wrong one. `key` pins the
    // conversation this call started against, mirroring `send()`'s own
    // `key`.
    let key = conversationKey
    let previousDraft = currentState.draft
    setDraft(text)
    await send()
    if !previousDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
      mutate(key) { $0.draft = previousDraft }
    }
  }

  /// Spec 3.9: a workspace (account/instance) change must not let a
  /// previous workspace's successful refresh keep entitling the trust line
  /// before anything has been refreshed against the new one. Called from
  /// `AccountModel.onWorkspaceChanged`.
  public func invalidateTrust() {
    lastRefreshSucceeded = false
  }

  /// A workspace (account/instance) change drops the WHOLE chat directory
  /// — not just the trust flag. `conversations` and `agents` are retained,
  /// process-independent state that
  /// `refreshConversations()`/`refreshAgents()` deliberately MERGE into
  /// (`mergedByID` keeps a row the latest listing did not mention) rather
  /// than replace, precisely so a listing lagging the same workspace never
  /// drops a row it simply hasn't caught up to yet. That same merge is
  /// exactly why a workspace switch must clear these arrays outright: a
  /// previous workspace's rows are not "not yet caught up", they belong to
  /// a different account/instance and must never be merged with the new
  /// one's. `agentCards` and every per-conversation `states` transcript
  /// cache are dropped for the same reason.
  ///
  /// A workspace switch must also drop the LIVE session, not just the cached
  /// lists — spec 3.9's "a CLI configuration switch can never mix
  /// workspaces" covers the connection itself, not only what the rail shows.
  /// Without this, the very same sweep that invalidated these caches would
  /// go on to reconcile the still-selected conversation against the NEW
  /// workspace's `--all` listing, find it absent (it belongs to the OLD
  /// workspace), and mislabel a perfectly live conversation "deleted on the
  /// web" — the precedent for tearing down a live session on a configuration
  /// change is `handleExecutablePathChanged()` below; this reuses the same
  /// `disconnect(cancelRunningTurn:)`, only keyed explicitly (see that
  /// method's `key` parameter) since `selectedConversationID` is cleared
  /// right here, synchronously, before `disconnect`'s async body ever runs.
  /// `directoryEpoch` is bumped too: `refreshConversations()` /
  /// `refreshAgents()` treat it as a fence, discarding (and re-issuing once)
  /// an in-flight listing from the OLD workspace that lands after this call
  /// — otherwise `mergedByID` would repopulate the just-emptied rail with
  /// workspace A's rows.
  public func invalidateWorkspace() {
    agentThreadIDs = []
    agentThreadLaunchKeys = []
    // Everything below is synchronous. The old child's records already
    // queued behind this call (a late SESSION, an answer, CLI_EXIT) carry
    // the old `connectionGeneration` and are dropped by `apply`'s check; a
    // queued transition is cancelled; and the old controller is detached
    // from the model HERE, then shut down on its own — the previous
    // `disconnect(cancelRunningTurn:key:)` ran later, could reach whatever
    // controller the NEW workspace had connected by then, and wrote the old
    // child's stderr/abandonment notes into the new workspace's (just
    // emptied) `states`.
    connectionGeneration += 1
    workspaceEpoch += 1
    pendingTransition = nil
    // A copy still fetching the previous workspace's transcript no longer
    // holds the Copy button.
    isCopyingTranscript = false
    let doomed = controller
    controller = nil
    isConnected = false
    sessionInfo = nil
    connectionError = nil
    deletedElsewhereNotice = nil
    transportFailureSummary = nil
    resetLiveFields()
    conversations = []
    // The previous workspace's locally inserted rows are not "pending" here.
    pendingConversationIDs = []
    agents = []
    agentCards = []
    agentCardsError = nil
    agentCardsLoaded = false
    agentCardsLoad.cancel()
    states = [:]
    lastRefreshSucceeded = false
    hasListedConversations = false
    directoryEpoch += 1
    selectedConversationID = nil
    acknowledgedSeq = [:]
    reconciledRailSeq = [:]
    // An in-flight `transition` needs no handle here: its `detach()` and
    // `launch(_:)` both re-check `workspaceEpoch`/`connectionGeneration`
    // after every suspension, and a controller `launch` had already
    // assigned is exactly `doomed`.
    if let doomed {
      Task { _ = await doomed.shutdown(.graceful(cancelRunningTurn: nil)) }
    }
  }

  /// Spec 3.9: a rename on the web updates the open conversation's title in
  /// place; an archive marks it read-only and is otherwise left to the
  /// Chats page's own filter (the row simply stops matching "active"
  /// there); an id absent from `rows` shows the note and disconnects — a
  /// running turn is not force-cancelled (only termination does that), but
  /// the connection itself is torn down since the server no longer has this
  /// conversation to talk to (or, for the "archived" case, cannot resume it
  /// from here).
  ///
  /// `rows` MUST be a fresh, unmerged `chat sessions --all` listing — never
  /// `chat.conversations` (which `mergedByID` deliberately keeps rows the
  /// latest `--active` listing did not mention) and never an
  /// `--active`-only listing (which cannot distinguish "archived" from
  /// "deleted": both are simply absent). Only against an `--all` fetch is
  /// "absent" proof of an actual delete rather than an archive or a caching
  /// lag. See `ChatModelDirectory.fetchAllConversationsForReconciliation`.
  ///
  /// Idempotent — a conversation already flagged deleted does not
  /// re-enter the notice/disconnect branch on every subsequent refresh
  /// (each of which would otherwise flip `isShuttingDown` again and spawn
  /// another no-op `disconnect` `Task`).
  public func reconcileSelectedConversation(with rows: [ConversationRow]) {
    reconcileSelectedConversation(with: rows, listedAt: selectionTicket)
  }

  public func reconcileSelectedConversation(with rows: [ConversationRow], listedAt ticket: UInt64?) {
    guard let id = selectedConversationID, !id.hasPrefix("new:") else { return }
    guard let fresh = rows.first(where: { $0.id == id }) else {
      guard ticket == selectionTicket, !agentThreadIDs.contains(id), deletedElsewhereNotice == nil
      else { return }
      deletedElsewhereNotice = Vocabulary.chatDeletedOnTheWeb
      disconnectIfStillConnected(to: controller)
      return
    }
    deletedElsewhereNotice = nil
    if let index = conversations.firstIndex(where: { $0.id == id }) {
      conversations[index] = fresh
    }
    // Read-only follows the listing both ways: archived elsewhere locks the
    // composer, unarchived elsewhere unlocks it again. Unlocking is only
    // done for the live session — a conversation shown without a connection
    // may be read-only for another reason (no agent to resume it with).
    if fresh.archived == true {
      mutate(id) { $0.isReadOnly = true }
    } else if fresh.archived == false, controller != nil, sessionInfo?.sessionID == id {
      mutate(id) { $0.isReadOnly = false }
    }
  }

  /// A mutation the DESKTOP itself just performed (today: a Chats-page
  /// delete) reconciles silently — the user did it, there is nothing on the
  /// web to explain, and it may well be a reversible soft delete. Never the "deleted on the web" wording, which
  /// `reconcileSelectedConversation` reserves for a refresh that finds the
  /// row genuinely gone server-side.
  public func reconcileLocallyDeletedConversation(_ id: String) {
    conversations.removeAll { $0.id == id }
    pendingConversationIDs.remove(id)
    guard selectedConversationID == id else { return }
    deletedElsewhereNotice = nil
    disconnectIfStillConnected(to: controller)
  }

  /// Tears down `target` — the connection of the conversation just found
  /// deleted — once any transition in flight has settled, and only if it is
  /// still the live connection. A switch the user started meanwhile already
  /// detached it; the connection that switch produced belongs to another
  /// conversation and must not be closed, nor its launch refused by a
  /// shutdown flag raised on the deleted conversation's behalf.
  private func disconnectIfStillConnected(to target: ChatSessionController?) {
    guard let target else { return }
    Task {
      while let running = transitionTask { await running.value }
      guard controller === target else { return }
      _ = await disconnect(cancelRunningTurn: false)
    }
  }

  /// The server's 409 on send while another client is already answering
  /// this conversation (spec 3.9). The real code is `turn_in_flight` —
  /// `app/api/agent_sessions.py:309` raises `409 {"code":
  /// "turn_in_flight"}` server-side, and `cli/commands/chat_jsonl.py:591`
  /// emits the same code for its own local refusal via `CLI_ERROR` —
  /// verified read-only on `pd-desktop-web-ia-parity`. Nothing anywhere
  /// emits the invented `conversation_busy` this constant used to hold,
  /// which made the whole branch below dead code.
  static let turnInFlightCode = "turn_in_flight"
  /// The previous request on this connection may still be running — not a
  /// flat rejection, so it must never share that code's wording.
  static let sessionUncertainCode = "session_uncertain"

  /// The wording `failSend` records for a rejected send: the spec's own
  /// copy for the named 409, a general fallback for most other rejections,
  /// and — for `session_uncertain` — no tag at all: `executionMayContinue`'s
  /// own uncertainty banner already tells the truthful story ("may still be
  /// running"), and tagging the same event "could not accept that message"
  /// would flatly contradict it.
  static func rejectionText(code: String) -> String? {
    switch code {
    case turnInFlightCode: return Vocabulary.chatAnsweringElsewhere
    case sessionUncertainCode: return nil
    default: return Vocabulary.chatSendRejected
    }
  }

  /// The server's own 409 arrives as a `TURN_END` with `outcome:
  /// "http_error"` and the code buried at `error.body.detail.code` —
  /// never as a `CLI_ERROR` (that path is only the CLI's own LOCAL
  /// refusal, `cli_error(..., "turn_in_flight", ...)` in `chat_jsonl.py`,
  /// before it ever asks the server). Both paths must recognize the same
  /// code.
  private func refreshAfterConversationBusy() {
    Task { [weak self] in
      guard let self else { return }
      await self.refreshConversations()
      guard case .success(let executable) = self.executableLocator() else { return }
      let ticket = self.selectionTicket
      if let rows = await self.fetchAllConversationsForReconciliation(executable: executable) {
        self.reconcileSelectedConversation(with: rows, listedAt: ticket)
      }
    }
  }

  /// Test seam: pins `selectedConversationID` without a real transition, so
  /// `reconcileSelectedConversation(with:)` can be exercised without
  /// spawning a CLI child.
  func selectConversationForTesting(_ id: String) {
    selectedConversationID = id
  }

  // MARK: - Agent selector and suggestion chips

  /// The `AgentCard` behind the currently open conversation's agent, if
  /// known — resolved via the conversation's `agentID` against the loaded
  /// `agentCards` (moved from `ChatComposerView` so it is directly
  /// testable).
  public var currentAgentCard: AgentCard? {
    guard let conversationID = selectedConversationID,
      let agentID = conversations.first(where: { $0.id == conversationID })?.agentID
    else { return nil }
    return agentCards.first { $0.id == agentID }
  }

  /// The composer's agent-selector label (spec 3.2): "Agnes" only when the
  /// resolved card is genuinely the account's default. While `agentCards`
  /// has not loaded, failed, or does not (yet) contain a matching row, this
  /// falls back to the plain `AgentRow` name the conversation list already
  /// has — never the brand name for a named agent.
  public var currentAgentSelectorLabel: String {
    if let card = currentAgentCard {
      return card.ownership.kind == "default"
        ? Vocabulary.brandDefaultName : (card.name ?? card.slug ?? Vocabulary.brandDefaultName)
    }
    if let name = agentForCurrentConversation?.name, !name.isEmpty {
      return name
    }
    return Vocabulary.brandDefaultName
  }

  /// Spec 3.2's agent-scoped intro: shown for an EMPTY conversation (never
  /// one with any items yet) whose session names a named, non-default
  /// agent — from Agents → Chat, the composer's own selector, or a resumed
  /// conversation that never got a first message (gated on the session's
  /// agent rather than on whether the conversation was just opened fresh —
  /// a resumed, still-empty agent-scoped conversation gets the same intro
  /// a freshly opened one does).
  public var agentScopedIntroAgent: AgentCard? {
    guard currentState.items.isEmpty, let agentID = sessionInfo?.agentID else { return nil }
    guard let card = agentCards.first(where: { $0.id == agentID }) else { return nil }
    guard card.ownership.kind != "default" else { return nil }
    return card
  }

  /// The account's default agent (`ownership.kind == "default"`) — the
  /// implicit target of a "Suggested for you" chip clicked before any
  /// conversation exists.
  public var defaultAgentSlug: String? {
    agentCards.first { $0.ownership.kind == "default" }?.slug
  }

  var isDefaultAgentKnownMissing: Bool {
    defaultAgentSlug == nil && (agentCardsLoaded || agentCardsError != nil)
  }

  private func resolveDefaultAgentSlug() async -> String? {
    let ticket = selectionTicket
    if defaultAgentSlug == nil { await refreshAgentCards() }
    guard ticket == selectionTicket, isEmptyChatState else { return nil }
    return defaultAgentSlug
  }

  /// Why a "Suggested for you" chip cannot be tapped right now; `nil` when
  /// it may be.
  public var suggestionChipBlockedReason: String? {
    if isTransitioning { return ChatGateReason.startingConversation }
    if isDefaultAgentKnownMissing { return ChatGateReason.noDefaultAgent }
    return nil
  }

  /// Spec 3.2: a "Suggested for you" chip clicked from the empty state (no
  /// conversation open yet) opens a new conversation with the account's
  /// default agent and sends the prompt as the first message once the
  /// session is connected — never `setDraft` before a connection exists, so
  /// a failed launch cannot strand the prompt in an unrelated conversation's
  /// draft (the launch failure's own `connectionError` is what surfaces the
  /// error). A chip inside an already-open conversation keeps using
  /// `sendSuggestion(_:)` instead.
  public func sendSuggestionFromEmptyState(_ text: String) async {
    guard suggestionChipBlockedReason == nil else { return }
    guard let slug = await resolveDefaultAgentSlug(), suggestionChipBlockedReason == nil else {
      return
    }
    await openNew(agentSlug: slug)
    // `canSend` alone would always read `false` here — its own empty-draft
    // check fires before `setDraft` below ever runs. `canIssueCommand` is
    // the same connection-liveness gate without that check; a failed launch
    // already left `connectionError` set for the empty state's banner, so
    // there is nothing more to surface here.
    guard canIssueCommand else { return }
    setDraft(text)
    await send()
  }

  /// The empty state's typed first message goes the suggestion chip's way —
  /// open the default agent, then send the text as the new conversation's
  /// first message. The draft moves only once a child actually connected.
  /// If the launch fails, the model returns to the empty state with the
  /// draft still in its composer and `connectionError` shown, so Send can
  /// retry — a placeholder conversation with no connection could never send
  /// it.
  private func sendFirstMessageFromEmptyState() async {
    guard firstMessageBlockedReason == nil else { return }
    let emptyKey = conversationKey
    guard let slug = await resolveDefaultAgentSlug(), firstMessageBlockedReason == nil,
      conversationKey == emptyKey
    else {
      return
    }
    let text = currentState.draft
    await openNew(agentSlug: slug)
    guard conversationKey != emptyKey else { return }
    guard controller != nil else {
      let failedKey = conversationKey
      selectedConversationID = nil
      if failedKey != emptyKey { pruneIfEmpty(failedKey) }
      return
    }
    mutate(emptyKey) { $0.draft = "" }
    pruneIfEmpty(emptyKey)
    setDraft(text)
    guard canIssueCommand else { return }
    await send()
  }

  public func setDraft(_ text: String) {
    mutate(conversationKey) { $0.draft = text }
  }

  // MARK: - Transitions

  public func openNew(agentSlug: String) async {
    await transition(.new(agentSlug: agentSlug))
  }

  public func select(conversationID: String) async {
    guard conversationID != selectedConversationID || controller == nil else { return }
    await transition(.resume(conversationID: conversationID))
  }

  /// Spec 3.2: "New chat" disconnects the
  /// current conversation exactly like `openNew`/`select` would (`detach()`
  /// marks a running turn `executionMayContinue` rather than dropping it)
  /// and lands on the empty chat state — no conversation selected, no CLI
  /// child spawned. Picking an agent happens afterward, from the chat
  /// screen's own agent picker, not from a rail-level modal up front.
  public func beginNewConversation() async {
    await transition(.none)
  }

  /// The coordinator. Requests coalesce — the latest wins — and the previous
  /// connection is shut down to real process exit before the next launch.
  ///
  /// A `Task` handle, not a bare `isTransitioning` bool: the bool alone let a
  /// coalesced caller's `await` return the instant it had merely *recorded*
  /// its request, before the transition it asked for had actually happened —
  /// `await model.select(id); render(model.currentState)` would then
  /// intermittently read the previous conversation's state. Every caller in a
  /// burst now awaits the same `Task`, so no `await` returns before the whole
  /// coalesced loop (every `detach()`/`launch()` pair it ran) has finished.
  /// `isTransitioning` remains published for the UI. Latched synchronously by
  /// `TerminationCoordinator.beginTermination` before it does anything else
  /// (including creating the `Task` that calls `disconnect`). Once set, no
  /// later switch request may start a new child — checked here so a switch
  /// requested after termination began does not even run `detach()`, and
  /// again in `launch(_:)` as a second, independent guard.
  public func beginTerminating() {
    isTerminating = true
  }

  /// Replaces the live child with a fresh one on the same session: a real
  /// detach (graceful exit, no cancel) then a resume launch, through the same
  /// coordinator every switch uses. Used by "Continue anyway", whose whole
  /// point is shedding the old child's `uncertain_op_id`.
  func restartOnFreshChild(conversationID: String) async {
    await transition(.resume(conversationID: conversationID))
  }

  private func transition(_ request: Transition) async {
    guard !isTerminating else { return }
    pendingTransition = request
    if let running = transitionTask {
      await running.value
      return
    }
    // Latched synchronously here, before the coordinator `Task` is even
    // created — mirroring `isTerminating`/`beginTerminating()`. Setting it
    // inside the `Task`'s own body instead left a window between this call
    // returning control (at the `await task.value` below) and the task's
    // body actually running: a reader on the MainActor in that window (the
    // empty state's `suggestionChipBlockedReason`, say) could observe
    // `isTransitioning == false` even though a transition had already been
    // requested and `transitionTask` was already non-nil.
    isTransitioning = true
    let task = Task { @MainActor in
      defer {
        isTransitioning = false
        transitionTask = nil
      }
      while let next = pendingTransition {
        pendingTransition = nil
        let epoch = workspaceEpoch
        await detach()
        // A workspace change during `detach()` cancels this request: it
        // named the previous workspace's conversation.
        guard epoch == workspaceEpoch else { continue }
        await launch(next)
      }
    }
    transitionTask = task
    await task.value
  }

  private func detach() async {
    guard let controller else { return }
    let epoch = workspaceEpoch
    // Detaching keeps the session and does not cancel the run: a REPL
    // disconnect does the same today.
    if turn.isActive {
      mutate(conversationKey) {
        $0.executionMayContinue = true
        $0.uncertainOpID = self.turn.opID
      }
    }
    _ = await controller.shutdown(.graceful(cancelRunningTurn: nil))
    // `invalidateWorkspace()` already reset the model and dropped this
    // controller; its evidence belongs to the previous workspace.
    guard epoch == workspaceEpoch else { return }
    // The controller (and the evidence it alone can read) is about to be
    // dropped — capture it into the retained state before that happens, not
    // after, or it is gone for good.
    await captureRetention(from: controller, key: conversationKey)
    self.controller = nil
    isConnected = false
    clearLiveState(key: conversationKey)
  }

  /// Resets everything about the *live connection* to its ground state,
  /// independent of `self.controller` — shared by `detach()` (about to
  /// relaunch), `disconnect(cancelRunningTurn:)` (about to go connectionless)
  /// and `reconcileDisconnection` (the connection is already gone), so none
  /// of them can leave the model reporting a running turn, a pending
  /// command, or a retained draft-in-flight against a controller that no
  /// longer exists.
  ///
  /// `key` names the conversation this teardown belongs to — every call site
  /// still has it (it is either `conversationKey`, unchanged since the
  /// controller being torn down was launched, or a `key` parameter already in
  /// hand), and it is what lets a dropped `history`/`upload` reservation be
  /// surfaced on the right conversation's transcript rather than silently
  /// discarded along with `pending`.
  private func clearLiveState(key: String) {
    // A delta buffered inside the current throttle window must be settled
    // into `key`'s transcript before anything else resets — otherwise the
    // tail of a still-streaming answer silently disappears on
    // detach/disconnect, and a leftover scheduled flush can later misapply
    // a stale buffer to whatever conversation is live by then.
    // `flushDeltas` itself cancels `flushTask` and empties the buffer when
    // there is something to flush; the explicit reset below is a backstop
    // for the case there was nothing pending (`resetLiveFields`).
    flushDeltas(key: key)
    if pending.history != nil {
      appendActivity(
        "History request abandoned: the connection closed before a result arrived.",
        raw: nil, key: key)
    }
    if pending.upload != nil {
      appendActivity(
        "Upload request abandoned: the connection closed before a result arrived.",
        raw: nil, key: key)
    }
    if let cancel = pending.cancel {
      appendActivity(
        "Cancel request abandoned: the connection closed before a result arrived "
          + "(target \(cancel.target)).",
        raw: nil, key: key)
    }
    retireOutstandingCards(key: key, turnOpID: nil)
    resetLiveFields()
  }

  /// The write-free half of `clearLiveState(key:)`: resets every live
  /// connection field without touching any transcript — what a workspace
  /// change needs, since there is no conversation left to note anything in.
  private func resetLiveFields() {
    flushTask?.cancel()
    flushTask = nil
    deltaBuffer.removeAll()
    deltaBufferKey = nil
    turn = .idle
    pending = PendingCommands()
    openAgentItemID = nil
    turnAgentItemID = nil
    sealedAgentItemIDs = []
    watermarkAttempt = nil
    watchdog?.cancel()
    watchdog = nil
    for task in cardExpiryTasks.values { task.cancel() }
    cardExpiryTasks = [:]
    // Only one turn is ever in flight across the whole model — a single live
    // controller at a time — so any retained draft text still here belongs
    // to a turn whose connection just ended; nothing will ever correlate it
    // again.
    sendTexts.removeAll()
    // A surface gated on a capability or a file listing must never stay
    // unlocked/populated after the process that reported it is gone.
    capabilities = []
    sessionFiles = []
    sessionFilesConversationID = nil
    sessionFilesTruncated = false
    filesError = nil
  }

  /// Reads the controller's stderr tail and retained-byte counter into the
  /// retained `ConversationState` before the controller (their only source)
  /// is dropped. Called from every site that clears `self.controller`.
  private func captureRetention(from controller: ChatSessionController, key: String) async {
    let tail = await controller.stderrTail()
    let bytes = await controller.retainedBytes()
    mutate(key) {
      $0.stderrTail = tail
      $0.retainedBytes = bytes
    }
  }

  private func launch(_ request: Transition) async {
    // A queued transition must not start a child after shutdown has begun —
    // `disconnect()` sets `isShuttingDown` before awaiting this task, so a
    // `launch(_:)` that has not yet reached this line has nothing else
    // guaranteeing it won't spawn an orphan.
    //
    // `isShuttingDown` alone is not enough — `disconnect()` resets it in a
    // `defer` on return, and it can finish (and the coordinator can already
    // have replied `true`) before a switch requested just beforehand ever
    // reaches this guard. `isTerminating` never resets, so it still catches
    // that case even though `transition(_:)`'s own guard above should
    // already have stopped a fresh request from getting this far.
    guard !isShuttingDown, !isTerminating else { return }
    connectionGeneration += 1
    transportFailureSummary = nil
    directoryEpoch += 1
    let generation = connectionGeneration
    connectionError = nil
    sessionInfo = nil
    isTranscriptBottomVisible = false
    visibleGeneration = nil
    // Spec 3.9: any earlier "deleted on the web" notice belongs to whatever
    // was open before this transition — every destination (a fresh
    // conversation, a resumed one, or the empty state) starts without it.
    deletedElsewhereNotice = nil

    let key: String
    var arguments: [String]
    switch request {
    case .none:
      // Nothing to launch: `detach()` (already run by `transition(_:)`
      // before this call) tore down any previous connection, and the empty
      // chat state needs no key/state of its own.
      selectedConversationID = nil
      return
    case .new(let slug):
      key = "new:\(UUID().uuidString)"
      // `--agent` never a positional slug: a slug equal to a subcommand name
      // (`sessions`, `skills`, `upload`) would be dispatched as the subcommand.
      arguments = ["chat", "--agent", slug, "--jsonl"]
    case .agentConversation(let slug):
      key = "new:\(UUID().uuidString)"
      agentThreadLaunchKeys.insert(key)
      arguments = ["chat", "--agent", slug, "--jsonl"]
    case .resume(let conversationID):
      key = conversationID
      // `--session` must be the LEADING option for the dispatcher's early
      // resolution to fire.
      arguments = ["chat", "--session", conversationID, "--jsonl"]
    }
    selectedConversationID = key
    if states[key] == nil { states[key] = ConversationState() }
    if case .resume(let id) = request,
      let row = conversations.first(where: { $0.id == id }), !row.isResumable
    {
      mutate(key) { $0.isReadOnly = true }
      connectionError =
        "This conversation has no agent and cannot be resumed from the desktop yet."
      return
    }

    let executable: URL
    switch executableLocator() {
    case .success(let url): executable = url
    case .failure(let error):
      connectionError = error.message
      // No controller was ever created, so there is no evidence to lose —
      // an empty placeholder left at a synthesized `"new:<UUID>"` key would
      // otherwise survive forever (each retry mints a fresh UUID).
      pruneIfEmpty(key)
      return
    }

    if case .new = request, await supportsNewSessionFlag(executable) {
      arguments.append("--new")
      guard generation == connectionGeneration else { return }
    }

    let launch = ChatLaunch(
      executable: executable,
      arguments: arguments,
      environment: [
        "NO_COLOR": "1",
        // Rules out the once-per-24h update probe that can precede HELLO.
        "AGNES_NO_UPDATE_CHECK": "1",
      ]
    )
    lastLaunch = launch

    let controller = ChatSessionController(
      generation: generation,
      runner: runnerFactory(),
      launch: launch
    ) { [weak self] recordGeneration, record in
      self?.apply(generation: recordGeneration, record: record)
    }
    self.controller = controller

    switch await controller.start() {
    case .ready(let info):
      guard generation == connectionGeneration else {
        // Overtaken while starting (a workspace change): nobody else owns
        // this child now, so it is reaped here rather than left running.
        _ = await controller.shutdown(.graceful(cancelRunningTurn: nil))
        return
      }
      isConnected = true
      sessionInfo = info
      adopt(info, key: key)
    case .failed(let message):
      // The controller's own reap after a failed startup is
      // fire-and-forget (see `ChatSessionController`'s doc comment), so it
      // proves a shutdown was requested but not that the child has actually
      // exited. The transition coordinator is exactly the caller the spec
      // means by "await the previous connection to real process exit before
      // the next launch" — an unawaited reap here could let the next launch
      // race a still-live previous child. `shutdown` is idempotent, so this
      // is a no-op beyond waiting when the controller's own reap already won.
      _ = await controller.shutdown(.forced)
      // A workspace change during startup already dropped this controller
      // and every state; nothing here may be written back.
      guard generation == connectionGeneration else { return }
      // Capture whatever the child said on stderr before startup failed —
      // often the only clue why (e.g. a bad CLI flag, a missing agent) — and
      // only then decide whether the placeholder state is worth keeping.
      await captureRetention(from: controller, key: key)
      pruneIfEmpty(key)
      guard generation == connectionGeneration else { return }
      connectionError = message
      isConnected = false
      self.controller = nil
    }
  }

  /// Drops an empty placeholder state left behind by a transition that never
  /// reached `SESSION` — otherwise a `.new` request's synthesized
  /// `"new:<UUID>"` key (moved out of `states` only by `adopt()`) survives
  /// forever after a startup failure that captured no evidence, and every
  /// retry mints a fresh UUID. Never prunes a state that carries real
  /// evidence (a captured stderr tail, a read-only marker, …) — only one
  /// that is still exactly the default.
  private func pruneIfEmpty(_ key: String) {
    if states[key] == ConversationState() {
      states[key] = nil
    }
  }

  private func supportsNewSessionFlag(_ executable: URL) async -> Bool {
    await featureProbe.availability(.newChatSession, executable: executable, cli: cli) == .available
  }

  public func openAgentThread(sessionID: String) async {
    agentThreadIDs.insert(sessionID)
    await select(conversationID: sessionID)
  }

  public func openAgentMainConversation(agentSlug: String) async {
    await transition(.agentConversation(agentSlug: agentSlug))
  }

  private func adopt(_ info: ChatSessionInfo, key: String) {
    if agentThreadLaunchKeys.remove(key) != nil || (info.resumed && key.hasPrefix("new:")) {
      agentThreadIDs.insert(info.sessionID)
    }
    // A brand-new conversation is keyed locally until SESSION names it.
    if key != info.sessionID {
      let carried = states[key] ?? ConversationState()
      states[key] = nil
      states[info.sessionID] = carried
      selectedConversationID = info.sessionID
    }
    // A fatal belongs to the connection that raised it: a child that has
    // just reached SESSION on this conversation is proof it is usable again.
    mutate(info.sessionID) {
      $0.isReadOnly = info.isArchived
      $0.lastFatal = nil
    }
    if !agentThreadIDs.contains(info.sessionID),
      !conversations.contains(where: { $0.id == info.sessionID })
    {
      conversations.insert(
        ConversationRow(id: info.sessionID, agentID: info.agentID), at: 0)
      pendingConversationIDs.insert(info.sessionID)
    }
    applyHistory(info.messages, historyTruncated: info.historyTruncated, key: info.sessionID)
    mutate(info.sessionID) {
      $0.agentPostSeq = info.agentPostSeq
      $0.earlierCursor = info.before
      $0.hasLoadedEarlier = false
    }
    noteSnapshot()
    evaluateReadAck()
  }

  static func historyItem(_ message: ChatHistoryMessage) -> TranscriptItem {
    let parsed = message.role == "assistant"
      ? NextActionsTrailer.parse(message.content)
      : NextActionsTrailer.Result(text: message.content, actions: [])
    let kind: TranscriptItem.Kind
    // The spec calls a non-standard history role "rendered as inspectable
    // entries" — carrying the original message payload onto the item is what
    // makes that literally true, now that `TranscriptItem.raw` is a
    // `JSONValue?` a view can format lazily instead of a
    // pre-formatted string this method would have had to build eagerly.
    var raw: JSONValue?
    switch message.role {
    case "user": kind = .user
    case "assistant": kind = .agent
    default:
      kind = .note
      raw = .object([
        "id": .string(message.id),
        "role": .string(message.role),
        "content": .string(message.content),
        "tool_calls": message.toolCalls ?? .null,
        "created_at": message.createdAt.map(JSONValue.string) ?? .null,
      ])
    }
    return TranscriptItem(
      id: message.id,
      kind: kind,
      role: message.role,
      text: parsed.text,
      actions: parsed.actions,
      isOpen: false,
      isPersisted: true,
      contentTruncated: message.contentTruncated,
      raw: raw,
      createdAt: message.createdAt
    )
  }

  // MARK: - Commands

  public func send() async {
    if isEmptyChatState {
      await sendFirstMessageFromEmptyState()
      return
    }
    // Reserve before the first suspension: `canSend` alone cannot serialize
    // two callers that both read it before either wrote.
    guard canSend, let controller else { return }
    let text = currentState.draft.trimmingCharacters(in: .whitespacesAndNewlines)
    let opID = opIDs.next()
    let key = conversationKey
    turn = .starting(opID: opID)
    // A fresh turn has no agent bubble yet — cleared here rather than only
    // at the end of the previous turn, so a turn that never touches
    // `closeOpenItem` (see `applyTurnEnd`) can't inherit a stale id.
    turnAgentItemID = nil
    sealedAgentItemIDs = []
    sendTexts[opID] = text
    mutate(key) { $0.draft = "" }
    appendItem(
      TranscriptItem(id: opID, kind: .user, role: "user", text: text), key: key)

    do {
      try await controller.send(.send(opID: opID, input: text, interactive: rendersInteractiveCards))
    } catch {
      // Never auto-retry a send.
      failSend(
        opID: opID, key: key, tag: "not sent: \(error.localizedDescription)", sentText: text)
    }
  }

  public func sendSuggestion(_ text: String) async {
    setDraft(text)
    await send()
  }

  public func stop() async {
    guard let controller, let target = turn.opID, pending.cancel == nil else { return }
    let opID = opIDs.next()
    pending.cancel = PendingCancel(opID: opID, target: target)
    do {
      try await controller.send(.cancel(opID: opID, targetOpID: target))
    } catch {
      pending.cancel = nil
      appendActivity("Cancel could not be sent: \(error.localizedDescription)", raw: nil)
    }
  }

  /// Bounded disconnect used by the termination coordinator and by
  /// `handleExecutablePathChanged()` below (Settings changing the CLI path
  /// while connected).
  ///
  /// `isShuttingDown` is set, and any in-flight `transitionTask` awaited,
  /// BEFORE the `controller` guard below — not after. `transition()` runs
  /// `detach()` then `launch(next)` on the MainActor with real suspension
  /// points in between (each an actor hop into `ChatSessionController`), so
  /// a caller landing between them would otherwise see `self.controller ==
  /// nil` — the state right after `detach()` clears the outgoing controller
  /// but before `launch()` assigns the incoming one — and return `.graceful`
  /// immediately. That let the still-running `launch()` go on to spawn a
  /// brand new child for the destination conversation with nothing left to
  /// ever shut it down. Awaiting `transitionTask` first lets that pair
  /// finish: `detach()`'s own shutdown call handles the outgoing controller,
  /// and `launch(_:)`'s own `isShuttingDown` guard (see below) stops the
  /// incoming one from ever starting, so there is always exactly one
  /// coherent outcome by the time this guard runs.
  ///
  /// `key` lets a caller that has ALREADY cleared `selectedConversationID` —
  /// `invalidateWorkspace()` below must do this synchronously, before this
  /// async body even starts running — still capture retention and post
  /// abandonment messages against the conversation that was actually live,
  /// rather than the empty `conversationKey` a cleared selection would
  /// otherwise resolve to. Every existing caller omits it and keeps reading
  /// the live `conversationKey`, unchanged.
  public func disconnect(cancelRunningTurn: Bool, key explicitKey: String? = nil) async
    -> ShutdownOutcome
  {
    isShuttingDown = true
    defer { isShuttingDown = false }
    if let running = transitionTask {
      await running.value
    }
    guard let controller else { return .graceful }
    let key = explicitKey ?? conversationKey
    let policy: ShutdownPolicy = .graceful(
      cancelRunningTurn: cancelRunningTurn ? turn.opID : nil)
    let outcome = await controller.shutdown(policy)
    await captureRetention(from: controller, key: key)
    self.controller = nil
    isConnected = false
    // `detach()` already reset the live-turn fields on its own teardown
    // path; `disconnect` must too, or the model keeps reporting a running
    // turn (and a live watchdog) against a controller that is already
    // `nil`.
    clearLiveState(key: key)
    if outcome == .remoteExecutionUnknown {
      mutate(key) { $0.executionMayContinue = true }
    }
    return outcome
  }

  /// Called by Settings when the configured Agnes CLI path changes while a
  /// conversation is connected. The live child was launched from the OLD
  /// executable, so leaving it running would silently contradict what
  /// Settings now shows as selected — this disconnects it (never cancelling
  /// a running turn; only termination does that) and leaves the
  /// conversation's existing `lastDisconnection` banner as an explicit
  /// reconnect notice. A no-op while nothing is connected.
  ///
  /// A launch still waiting for SESSION (`isConnected` false, but a
  /// controller or transition in flight) counts too, or its child — started
  /// from the old executable — comes up connected afterwards. It goes through
  /// `disconnect` rather than a generation bump plus a direct shutdown:
  /// `ChatSessionController.shutdown` is a no-op until the runner has
  /// returned a connection, so shutting down a controller that early would
  /// orphan the child. `disconnect` sets `isShuttingDown` (no command can be
  /// issued, a queued launch refuses to start), waits for the in-flight
  /// transition, then reaps whatever child it produced.
  public func handleExecutablePathChanged() async {
    guard isConnected || controller != nil || transitionTask != nil else { return }
    _ = await disconnect(cancelRunningTurn: false)
    mutate(conversationKey) {
      $0.lastDisconnection =
        "The Agnes CLI path changed in Settings. Reconnect to use the new executable."
    }
  }

  // MARK: - Record application

  /// Test seam: moves the directory epoch the way a transition does, without
  /// launching anything.
  func bumpDirectoryEpochForTesting() {
    directoryEpoch += 1
  }

  /// Test seam for a deliberately stale generation.
  func applyForTesting(generation: Int, record: ChatRecord) {
    apply(generation: generation, record: record)
  }

  private func apply(generation: Int, record: ChatRecord) {
    guard generation == connectionGeneration else { return }
    appliedRecordCount += 1
    let key = conversationKey

    switch record {
    case .hello(let hello):
      capabilities = Set(hello.capabilities)

    case .session(let info):
      sessionInfo = info
      adopt(info, key: key)

    case .event(let opID, _, let event, let raw):
      applyEvent(opID: opID, event: event, raw: raw, key: key)

    case .turnEnd(let end):
      applyTurnEnd(end, key: key)

    case .opResult(let opID, let op, let result):
      applyOpResult(opID: opID, op: op, result: result, key: key)

    case .cliError(let error):
      applyCLIError(error, key: key)

    case .fatal(let fatal):
      mutate(key) { $0.lastFatal = "\(fatal.code): \(fatal.message)" }
      appendActivity("Fatal: \(fatal.code) — \(fatal.message)", raw: fatal.body, key: key)
      if let sessionID = fatal.sessionID, !agentThreadIDs.contains(sessionID),
        !conversations.contains(where: { $0.id == sessionID })
      {
        conversations.insert(ConversationRow(id: sessionID), at: 0)
        pendingConversationIDs.insert(sessionID)
      }
      // The spec lists FATAL among the records that satisfy the malformed
      // watchdog; the fatal golden also carries a TURN_END right after it
      // (which disarms it anyway), but a FATAL is on its own already proof
      // enough that nothing more is coming for this op.
      watchdog?.cancel()
      watchdog = nil

    case .cliExit(let reason, let exitCode, let sessionID):
      if let sessionID, !agentThreadIDs.contains(sessionID),
        !conversations.contains(where: { $0.id == sessionID })
      {
        conversations.insert(ConversationRow(id: sessionID), at: 0)
        pendingConversationIDs.insert(sessionID)
      }
      reconcileDisconnection(
        summary: "The CLI exited (\(reason), status \(exitCode)).",
        sawCLIExit: true,
        key: key)

    case .unknownRecord(let type, let raw):
      appendActivity("Record: \(type)", raw: raw, key: key)

    case .malformedLine(let text):
      appendActivity("Malformed record discarded", raw: .string(text), key: key)
      armMalformedWatchdog(key: key)

    case .transportFailed(let error):
      // The runner is already shutting the child down; `.processExited`
      // follows. Reconcile now so a running turn is marked uncertain at
      // once rather than after the (bounded) shutdown escalation.
      appendActivity("Connection failed: \(error.message)", raw: nil, key: key)
      transportFailureSummary = error.message
      reconcileDisconnection(summary: error.message, sawCLIExit: false, key: key)

    case .processExited(let status):
      // `apply` is synchronous, so the capture has to be a spawned `Task` —
      // but the controller reference must be hoisted out *before* `apply`
      // returns and `controller` is set to `nil`, or there is nothing left
      // for that `Task` to read from.
      let priorController = controller
      let summary =
        transportFailureSummary.map { "\($0) The CLI process exited with status \(status)." }
        ?? "The CLI process exited with status \(status)."
      transportFailureSummary = nil
      reconcileDisconnection(
        summary: summary,
        sawCLIExit: false,
        key: key)
      controller = nil
      isConnected = false
      if let priorController {
        let epoch = workspaceEpoch
        Task {
          let tail = await priorController.stderrTail()
          let bytes = await priorController.retainedBytes()
          // The workspace may have changed while reading.
          guard epoch == self.workspaceEpoch else { return }
          self.mutate(key) {
            $0.stderrTail = tail
            $0.retainedBytes = bytes
          }
        }
      }
    }
  }

  private func applyEvent(opID: String?, event: AGUIEvent, raw: JSONValue, key: String) {
    if let opID, case .starting(let current) = turn, current == opID {
      turn = .running(opID: opID)
    }
    switch event {
    case .runStarted:
      if let opID, turn.opID == opID { turn = .running(opID: opID) }
    case .textDelta(let delta):
      appendDelta(delta, key: key)
    case .textEnd(let content):
      // `content` replaces the accumulated text — never appends.
      let unsealed = Self.removingSealedPrefix(
        content, sealed: sealedAgentItemIDs.compactMap { id in
          state(for: key).items.first { $0.id == id }?.text
        })
      closeOpenItem(replacingWith: unsealed.isEmpty ? nil : unsealed, tags: [], key: key)
    case .toolCallStart(let name, let args):
      appendActivity(name, raw: args ?? raw, key: key, role: ToolSteps.callRole)
    case .toolCallEnd(let result):
      appendActivity("Tool result", raw: result ?? raw, key: key, role: ToolSteps.resultRole)
    case .runFinished:
      retireOutstandingCards(key: key, turnOpID: opID)
    case .runError(let message, let code):
      // Not proof of stopping — TURN_END.remote_state decides.
      if let cardEvent = InteractiveCardDecoder.decode(type: "RUN_ERROR", raw: raw, turnOpID: opID) {
        applyCardEvent(cardEvent, key: key)
      }
      retireOutstandingCards(key: key, turnOpID: opID)
      appendActivity("Run error: \(message)\(code.map { " (\($0))" } ?? "")", raw: raw, key: key)
    case .truncated(let type, let bytes):
      appendActivity("\(type) payload dropped (\(bytes) bytes)", raw: raw, key: key)
    case .other(let type, _):
      if let cardEvent = InteractiveCardDecoder.decode(type: type, raw: raw, turnOpID: opID) {
        if case .request = cardEvent, let openID = openAgentItemID {
          sealedAgentItemIDs.append(openID)
          closeOpenItem(replacingWith: nil, tags: [], key: key)
        }
        applyCardEvent(cardEvent, key: key)
      } else {
        appendActivity("Event: \(type)", raw: raw, key: key)
      }
    }
  }

  private func applyTurnEnd(_ end: ChatTurnEnd, key: String) {
    var tags: [String] = []
    if !end.streamComplete { tags.append(TranscriptTag.possiblyIncomplete) }
    if end.droppedRecords > 0 {
      tags.append(TranscriptTag.recordsDropped(end.droppedRecords))
    }
    // The server's own `turn_in_flight` 409 arrives here as `outcome:
    // "http_error"` with the code at `error.body.detail.code` — never a
    // `CLI_ERROR` (`chat_jsonl.py:330-333` classifies a 409 caught calling
    // the server as `outcome: "http_error"` on `TURN_END`). Rendering
    // `end.outcome.wireValue` unconditionally used to tag the bubble with
    // the raw protocol string `http_error` — precisely what spec §1/§3.2
    // say the web never shows — and fired no refresh, so spec 3.9's rule
    // was dead code on this, the ONLY path the real server 409 actually
    // takes.
    let isConversationBusy = end.outcome == .httpError && end.httpErrorCode == Self.turnInFlightCode
    if isConversationBusy {
      tags.append(Vocabulary.chatAnsweringElsewhere)
    } else if end.outcome != .finished {
      tags.append(end.outcome.wireValue)
    }

    if turn.opID == end.opID {
      // "…with a refresh" (spec 3.9) — only for the turn this model is
      // still actually tracking, the same scoping the `CLI_ERROR` local-
      // refusal path (`applyCLIError`) uses; a stale/duplicate `TURN_END`
      // for an op this model has already moved past must not re-trigger it.
      if isConversationBusy { refreshAfterConversationBusy() }
      if openAgentItemID != nil {
        // The normal case: the answer is still streaming (or never closed by
        // an earlier TEXT_MESSAGE_END) — finalize it in place.
        closeOpenItem(replacingWith: nil, tags: tags, key: key)
      } else if let agentItemID = turnAgentItemID, !tags.isEmpty {
        // TEXT_MESSAGE_END already closed the answer's bubble before
        // TURN_END arrived (the common, well-behaved sequence). `closeOpenItem`
        // has nothing left to close — `openAgentItemID` is already nil — but
        // the tags TURN_END carries (possibly-incomplete, dropped records,
        // a non-finished outcome) still belong on that same bubble, not
        // nowhere.
        mutate(key) { state in
          if let index = state.items.firstIndex(where: { $0.id == agentItemID }) {
            state.items[index].tags.append(contentsOf: tags)
          }
        }
      }
      // Also tag the originating user item (its id is always `opID`, set in
      // `send()`) — the same belt-and-suspenders spot `reconcileDisconnection`
      // and the malformed-record watchdog already tag. This is what makes the
      // outcome visible even for a turn that produced no agent bubble at all
      // (an error before any TEXT_MESSAGE_CONTENT/END).
      //
      // Deliberately unconditional, not an `else` of the branch above: a
      // turn WITH an agent bubble gets tagged on both the bubble and its
      // originating user item, so `possibly incomplete` (for example) can
      // show twice in the transcript. That duplication is accepted here as
      // the safer default — the user item is the one guaranteed to exist for
      // every turn, so it must always carry the tag on its own; whether a
      // rendered row should suppress a tag it can see already shown on its
      // paired bubble is a display decision for Task 7, not a data decision
      // for this model. The server's own `turn_in_flight` 409 rejects the
      // send just as surely as the CLI's local refusal does (`failSend`,
      // below) — the message never reached anything — so it gets the
      // composer text back the same way, rather than silently dropping it as
      // this used to (only `sendTexts[end.opID] = nil`, no restore). Popped
      // BEFORE the mutate closure so the "nothing is lost to a refusal" rule
      // applies even if this branch has no other tags to append (kept for
      // symmetry with `failSend`, though `isConversationBusy` always adds
      // one today).
      let restoredDraftText = isConversationBusy ? sendTexts.removeValue(forKey: end.opID) : nil
      if !tags.isEmpty || restoredDraftText != nil {
        mutate(key) { state in
          if let index = state.items.firstIndex(where: { $0.id == end.opID }) {
            state.items[index].tags.append(contentsOf: tags)
          }
          if let restoredDraftText,
            state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
          {
            state.draft = restoredDraftText
          }
        }
      }
      // A clean finish means the turn's items are now persisted
      // server-side. Marking them here — rather than leaving that to a
      // later history fetch — is what lets `applyHistory`'s reconciliation
      // replace them with the server's own rows instead of keeping a
      // second, "unconfirmed" copy alongside those rows. Gated on
      // `!end.marksSessionUncertain` even though `.finished` should never
      // pair with an unknown remote state in practice — a turn the protocol
      // itself cannot vouch for must never be marked as safely persisted.
      if end.outcome == .finished, !end.marksSessionUncertain {
        markPersisted(itemID: end.opID, key: key)
        if let agentItemID = turnAgentItemID {
          markPersisted(itemID: agentItemID, key: key)
        }
        for sealedID in sealedAgentItemIDs {
          markPersisted(itemID: sealedID, key: key)
        }
      }
      retireOutstandingCards(key: key, turnOpID: end.opID)
      turn = .idle
      watchdog?.cancel()
      watchdog = nil
      sendTexts[end.opID] = nil
      turnAgentItemID = nil
      sealedAgentItemIDs = []
      onTurnFinished?()
    } else {
      appendActivity(
        "Turn \(end.opID) ended: \(end.outcome.wireValue)", raw: end.error, key: key)
    }

    // Deliberately outside the `turn.opID == end.opID` branch above: a
    // TURN_END for an op that is no longer the current turn (the watchdog
    // already idled it, or it is simply a late, unrelated record on this
    // connection) still means the protocol could not assert the remote side
    // stopped, and treating any uncertain TURN_END on this connection as the
    // session's own uncertainty is the conservative reading — never clearing
    // the marker on an unrelated TURN_END would be the unsafe alternative.
    if end.marksSessionUncertain {
      mutate(key) {
        $0.executionMayContinue = true
        $0.uncertainOpID = end.opID
      }
    }
  }

  private func applyOpResult(opID: String?, op: String, result: JSONValue, key: String) {
    if let opID, pending.cancel?.opID == opID {
      pending.cancel = nil
      let applied = result["applied"]
      // An absent key (`nil`) means the same thing as an explicit `null`:
      // the server did not say. `applied?.isNull` alone misses the absent
      // case — optional chaining on a `nil` `JSONValue?` yields `nil`, not
      // `true` — and used to fall into the "unknown" wording below anyway,
      // just phrased as if the key had been present and simply unreadable.
      appendActivity(
        applied == nil || applied?.isNull == true
          ? "Cancel delivered; whether it applied is unknown."
          : "Cancel delivered (applied: \(applied?.boolValue.map(String.init) ?? "unknown")).",
        raw: result, key: key)
      return
    }
    if let opID, pending.history == opID {
      pending.history = nil
      applyHistoryResult(result, key: key)
      return
    }
    if let opID, pending.upload == opID {
      pending.upload = nil
      applyUploadResult(result, opID: opID, key: key)
      return
    }
    if let opID, pending.earlier == opID {
      pending.earlier = nil
      applyEarlierPage(result, key: key)
      return
    }
    if let opID, pending.watermark == opID {
      pending.watermark = nil
      let attempt = watermarkAttempt
      watermarkAttempt = nil
      if applyHistoryResult(result, key: key), let attempt {
        reconciledRailSeq[attempt.sessionID] = attempt.railSeq
      }
      return
    }
    if let opID, let requestID = pending.cardOps.removeValue(forKey: opID) {
      applyCardOpResult(result, requestID: requestID, key: key)
      return
    }
    appendActivity("Result: \(op)", raw: result, key: key)
  }

  private func applyCLIError(_ error: ChatCLIError, key: String) {
    let label = "\(error.code)\(error.reason.map { " (\($0))" } ?? "")"

    if let opID = error.opID, turn.opID == opID {
      // A rejected send has exactly one CLI_ERROR and no lifecycle. Spec
      // 3.9: the server's `turn_in_flight` 409 renders its own named
      // wording rather than a raw code (Task 8). This is the CLI's own
      // LOCAL refusal path — the server's 409 arrives instead as a
      // `TURN_END` `http_error`, handled in `applyTurnEnd`.
      failSend(opID: opID, key: key, tag: Self.rejectionText(code: error.code))
      // "…with a refresh" — the 409 means someone else is mid-turn on
      // this conversation right now, so the listing (which reflects
      // `last_message_at`/state) and the conversation's own history are
      // both worth re-checking immediately rather than waiting for the
      // next scheduled sweep.
      if error.code == Self.turnInFlightCode {
        refreshAfterConversationBusy()
      }
    }
    if let opID = error.opID, pending.cancel?.opID == opID { pending.cancel = nil }
    if let opID = error.opID, pending.upload == opID { pending.upload = nil }
    if let opID = error.opID, pending.history == opID { pending.history = nil }
    if let opID = error.opID, pending.earlier == opID { pending.earlier = nil }
    if let opID = error.opID, pending.watermark == opID {
      pending.watermark = nil
      watermarkAttempt = nil
    }
    if let opID = error.opID, let requestID = pending.cardOps.removeValue(forKey: opID) {
      applyCardOpError(error, requestID: requestID, key: key)
    }

    if error.code == Self.sessionUncertainCode {
      mutate(key) {
        $0.executionMayContinue = true
        $0.uncertainOpID = error.uncertainOpID ?? $0.uncertainOpID
      }
    }
    appendActivity("Command refused: \(label) — \(error.message)", raw: error.body, key: key)
  }

  /// Ends a send that never reached the CLI. The turn state is model-wide
  /// and belongs to whichever connection is live NOW: a write still queued
  /// on an old controller can fail after a switch has torn that connection
  /// down and the next conversation has started its own turn, so only the
  /// op that still owns `turn` may reset it (and its watchdog). The item tag
  /// and the draft restore are keyed by `key` and always apply — `sentText`
  /// carries the text because a teardown already emptied `sendTexts`.
  ///
  /// `tag`: the text this rejection appends to the originating user item,
  /// `nil` when the rejection is better left to another, more truthful
  /// indicator already on screen (`Self.rejectionText`'s `session_uncertain`
  /// case). The raw wire code always still reaches the activity feed via
  /// `applyCLIError`'s own `appendActivity` call, regardless of `tag`.
  private func failSend(opID: String, key: String, tag: String?, sentText: String? = nil) {
    let text = sendTexts.removeValue(forKey: opID) ?? sentText
    if turn.opID == opID {
      turn = .idle
      watchdog?.cancel()
      watchdog = nil
    }
    mutate(key) { state in
      if let tag, let index = state.items.firstIndex(where: { $0.id == opID }) {
        state.items[index].tags.append(tag)
      }
      // The composer gets the text back; nothing is lost to a refusal.
      if let text, state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        state.draft = text
      }
    }
  }

  private func reconcileDisconnection(summary: String, sawCLIExit: Bool, key: String) {
    flushDeltas(key: key)
    let hadTurn = turn.isActive
    if hadTurn {
      var tags = [TranscriptTag.cancelledLocally, TranscriptTag.unknown]
      if !sawCLIExit { tags.append(TranscriptTag.interruptedNoCLIExit) }
      closeOpenItem(replacingWith: nil, tags: tags, key: key)
      if let opID = turn.opID {
        mutate(key) { state in
          if let index = state.items.firstIndex(where: { $0.id == opID }) {
            state.items[index].tags.append(contentsOf: tags)
          }
        }
      }
      mutate(key) {
        $0.executionMayContinue = true
        $0.uncertainOpID = self.turn.opID
      }
    }
    clearLiveState(key: key)
    mutate(key) { $0.lastDisconnection = summary }
    if sawCLIExit { isConnected = false }
    // A `CLI_EXIT` landing while `TerminationCoordinator` is already inside
    // its bounded shutdown wait must not spawn `agnes chat sessions` — that
    // child can outlive `reply(true)`. `refreshConversations()` guards this
    // itself too, but refusing to even schedule the `Task` here is one
    // fewer place a future caller could reintroduce the same window.
    guard !isTerminating else { return }
    Task { await self.refreshConversations() }
  }

  private func armMalformedWatchdog(key: String) {
    guard let opID = turn.opID else { return }
    watchdog?.cancel()
    let seconds = malformedWatchdogSeconds
    watchdog = Task { [weak self] in
      try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
      guard !Task.isCancelled, let self, self.turn.opID == opID else { return }
      self.closeOpenItem(
        replacingWith: nil, tags: [TranscriptTag.interruptedMalformedRecord], key: key)
      self.mutate(key) { state in
        if let index = state.items.firstIndex(where: { $0.id == opID }) {
          state.items[index].tags.append(TranscriptTag.interruptedMalformedRecord)
        }
        state.executionMayContinue = true
        state.uncertainOpID = opID
      }
      self.turn = .idle
      // The send this op reserved can never be correlated to anything now —
      // its connection has stopped producing usable records.
      self.sendTexts.removeValue(forKey: opID)
    }
  }

  // MARK: - Transcript helpers

  private var deltaBuffer: [String: String] = [:]
  /// The conversation `deltaBuffer` currently belongs to. A scheduled flush
  /// only drains the buffer when this still matches the key it was scheduled
  /// for; `clearLiveState` clears both together on teardown, so a task that
  /// wakes after the conversation has since switched finds a mismatch and
  /// does nothing instead of misapplying stale text to the wrong
  /// conversation's items. Belt-and-suspenders on top of
  /// `flushTask?.cancel()`, which alone cannot stop a task already past its
  /// `Task.sleep` when teardown runs.
  private var deltaBufferKey: String?
  private var throttle = TranscriptPublishThrottle()
  private var flushTask: Task<Void, Never>?

  private func appendDelta(_ delta: String, key: String) {
    guard !delta.isEmpty else { return }
    if openAgentItemID == nil {
      let id = "agent-\(UUID().uuidString)"
      openAgentItemID = id
      turnAgentItemID = id
      appendItem(
        TranscriptItem(id: id, kind: .agent, role: "assistant", text: "", isOpen: true), key: key)
    }
    guard let openID = openAgentItemID else { return }
    deltaBuffer[openID, default: ""] += delta
    deltaBufferKey = key

    if throttle.shouldPublish() {
      flushDeltas(key: key)
    } else if flushTask == nil {
      flushTask = Task { [weak self] in
        try? await Task.sleep(
          nanoseconds: UInt64(TranscriptPublishThrottle.interval * 1_000_000_000))
        guard let self else { return }
        self.flushTask = nil
        guard self.deltaBufferKey == key else { return }
        self.flushDeltas(key: key)
      }
    }
  }

  /// Also called before any transition that reads the item's text (closing
  /// it, finalizing a turn, disconnecting, tearing down), so no delta is ever
  /// lost to the timer. Cancels any still-pending scheduled flush: after this
  /// call the buffer is empty, so a woken timer task would only no-op, and a
  /// redundant wake is worth removing rather than merely tolerating.
  func flushDeltas(key: String) {
    guard !deltaBuffer.isEmpty else { return }
    let pendingDeltas = deltaBuffer
    deltaBuffer = [:]
    deltaBufferKey = nil
    throttle.markPublished()
    flushTask?.cancel()
    flushTask = nil
    mutate(key) { state in
      for (id, text) in pendingDeltas {
        guard let index = state.items.firstIndex(where: { $0.id == id }) else { continue }
        state.items[index].text += text
        state.items[index].byteCount = state.items[index].text.utf8.count
        state.items[index].revision += 1
      }
    }
  }

  private func closeOpenItem(replacingWith content: String?, tags: [String], key: String) {
    flushDeltas(key: key)
    guard let openID = openAgentItemID else {
      if let content, !content.isEmpty {
        let id = "agent-\(UUID().uuidString)"
        turnAgentItemID = id
        let parsed = NextActionsTrailer.parse(content)
        appendItem(
          TranscriptItem(
            id: id, kind: .agent, role: "assistant", text: parsed.text,
            actions: parsed.actions, isOpen: false, tags: tags),
          key: key)
      }
      return
    }
    mutate(key) { state in
      guard let index = state.items.firstIndex(where: { $0.id == openID }) else { return }
      if let content { state.items[index].text = content }
      let parsed = NextActionsTrailer.parse(state.items[index].text)
      state.items[index].text = parsed.text
      state.items[index].actions = parsed.actions
      state.items[index].tags.append(contentsOf: tags)
      state.items[index].isOpen = false
      state.items[index].revision += 1
    }
    openAgentItemID = nil
  }

  /// The one place an activity item's id is minted.
  static func activityID() -> String { "activity-\(UUID().uuidString)" }

  /// `internal`, not `private`: `ChatModelDirectory.swift` reuses this instead
  /// of hand-rolling its own copy of the same `TranscriptItem(kind: .activity,
  /// …)` shape — the same reasoning already applied to `pending` and
  /// `conversationsError`/`agentsError` above.
  func appendActivity(
    _ text: String, raw: JSONValue?, key: String? = nil, role: String = "system"
  ) {
    // The raw payload is stored as-is, never pretty-printed here.
    // `JSONValue.prettyPrinted`'s own doc comment says this is never done on
    // arrival; formatting a `HELLO.limits. event_payload_bytes`-sized (up to
    // 4 MiB) payload synchronously, on the main actor, for every tool
    // call/result/unknown event/refusal was exactly that violation. The
    // inspector views format lazily, off the main actor, only for the item
    // the user actually expands.
    appendItem(
      TranscriptItem(
        id: Self.activityID(),
        kind: .activity,
        role: role,
        text: text,
        raw: raw
      ),
      key: key ?? conversationKey)
  }

  private func appendItem(_ item: TranscriptItem, key: String) {
    mutate(key) { $0.items.append(item) }
  }

  func mutate(_ key: String, _ body: (inout ConversationState) -> Void) {
    var state = states[key] ?? ConversationState()
    body(&state)
    states[key] = state
  }

  /// Flips an item from "local, unresolved" to "persisted server-side" in
  /// place, clearing `isUnconfirmed` at the same time — a clean finish is
  /// proof positive, not merely "no longer flagged suspicious", so leaving
  /// a stale `true` behind would be its own lie.
  private func markPersisted(itemID: String, key: String) {
    mutate(key) { state in
      if let index = state.items.firstIndex(where: { $0.id == itemID }) {
        state.items[index].isPersisted = true
        state.items[index].isUnconfirmed = false
      }
    }
  }

  /// Test seam used by `testCanSendRequiresEveryGateAtOnce`.
  func setUncertainForTesting() {
    mutate(conversationKey) { $0.executionMayContinue = true }
  }

  /// Used by `ChatModelDirectory.swift`'s `refreshHistory`, `upload` and
  /// `cancelUncertainTurn` to reserve an op id the same way `send()` does.
  func nextOpID() -> String { opIDs.next() }

  /// Test seam: awaits any throttled flush the last delta scheduled but did
  /// not run synchronously, so a test can observe the coalesced text right
  /// after a delta burst instead of sleeping a fixed amount. A no-op when
  /// nothing is scheduled (`flushTask` is `nil`).
  func awaitPendingFlushForTesting() async {
    await flushTask?.value
  }
}
