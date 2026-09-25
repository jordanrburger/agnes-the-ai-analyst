import Foundation

/// The minimal `UserDefaults` surface `AppModel` needs. Fix round 2, Minor
/// N4: `UserDefaults(suiteName:)` leaves a `.plist` file under
/// `~/Library/Preferences` even after `removePersistentDomain` AND an
/// explicit file delete in `tearDown` — `cfprefsd` can hold a dirty write
/// for the domain and re-flush it to disk after the delete, so no
/// disk-backed suite is fully reliable to clean up from a test. Tests
/// inject `InMemoryAppDefaults` instead — a volatile double that never
/// touches disk at all, per the coordinator's ruling.
protocol AppDefaultsProviding {
  func bool(forKey key: String) -> Bool
  func string(forKey key: String) -> String?
  func set(_ value: Bool, forKey key: String)
  func set(_ value: String, forKey key: String)
}

extension UserDefaults: AppDefaultsProviding {
  func set(_ value: String, forKey key: String) {
    self.set(value as Any?, forKey: key)
  }
}

/// A volatile, in-memory `AppDefaultsProviding` — backs onto a plain
/// dictionary, never disk. `@unchecked Sendable`: only ever constructed and
/// used on the main actor (matching `AppModel` itself), same as
/// `UserDefaults` being implicitly `Sendable` by Foundation's own
/// (unaudited) annotation.
final class InMemoryAppDefaults: AppDefaultsProviding, @unchecked Sendable {
  private var storage: [String: Any] = [:]

  func bool(forKey key: String) -> Bool { storage[key] as? Bool ?? false }
  func string(forKey key: String) -> String? { storage[key] as? String }
  func set(_ value: Bool, forKey key: String) { storage[key] = value }
  func set(_ value: String, forKey key: String) { storage[key] = value }
}

@MainActor
final class AppModel: ObservableObject {
  /// The web's four IA destinations (spec 3.1). The old marketplace catalog
  /// screen, One-shot runs and Settings left this list — "Removed from the
  /// rail: Marketplace, One-shot runs, Settings as a destination" — but
  /// their underlying AppModel state and views are untouched here: Task 4
  /// replaces the catalog screen with Library, Task 9 replaces Settings
  /// with Desktop settings and adds the Developer menu that makes One-shot
  /// runs reachable again.
  enum Destination: String, CaseIterable, Identifiable {
    case chat
    case chats
    case library
    case agents

    var id: String { rawValue }

    /// Titles come from the catalog, never from this enum (Task 10).
    var title: String {
      switch self {
      case .chat: Vocabulary.railNewChat
      case .chats: Vocabulary.railViewAllChats
      case .library: Vocabulary.railLibrary
      case .agents: Vocabulary.railAgents
      }
    }

    var systemImage: String {
      switch self {
      case .chat: "plus"
      case .chats: "bubble.left.and.bubble.right"
      case .library: "doc.text"
      case .agents: "cpu"
      }
    }

    /// Spec 3.1: Agents only with `can_agent_profiles`; chat surfaces only
    /// with `can_chat`. An unknown account shows everything but Agents, so a
    /// pre-`whoami` window never flashes a surface the user may not have.
    func isVisible(for identity: AccountIdentity?) -> Bool {
      switch self {
      case .agents: identity?.features.canAgentProfiles ?? false
      case .chat, .chats: identity?.features.canChat ?? true
      case .library: true
      }
    }
  }

  enum RunInspectorTab: String, CaseIterable, Identifiable {
    case run = "Run"
    case agent = "Agent"
    case events = "Events"

    var id: String { rawValue }
  }

  enum CLIStatus: Equatable {
    case idle
    case checking
    case ready(version: String)
    case unavailable(String)
  }

  @Published var selectedDestination: Destination = .chat
  @Published var preferredExecutablePath: String {
    didSet {
      defaults.set(preferredExecutablePath, forKey: Self.executablePathKey)
      invalidateCLISelection()
    }
  }
  @Published var agentSlug: String {
    didSet {
      defaults.set(agentSlug, forKey: Self.agentSlugKey)
      if oldValue != agentSlug {
        agentUsage = nil
        agentUsageError = nil
      }
    }
  }
  @Published var prompt = ""
  @Published var runInspectorTab: RunInspectorTab = .run

  @Published private(set) var cliStatus: CLIStatus = .idle
  /// Whether the CLI executable's resolve-and-verify (`agnes --version`)
  /// pass is in flight.
  @Published private(set) var isVerifyingCLI = false

  @Published private(set) var runs: [AgentRunRecord] = []
  @Published var selectedRunID: UUID?
  @Published private(set) var isRunningAgent = false
  @Published private(set) var isStoppingAgent = false
  @Published private(set) var agentUsage: AgentUsage?
  @Published private(set) var agentUsageError: String?
  @Published private(set) var isLoadingAgentUsage = false

  // MARK: - Navigation, rail and search (Task 3, spec 3.1/5.9)

  @Published var isRailCollapsed: Bool {
    didSet { defaults.set(isRailCollapsed, forKey: Self.railCollapsedKey) }
  }
  @Published var railSearchTerm = ""
  @Published private(set) var searchResults: SearchResponse?
  @Published private(set) var searchError: String?
  @Published private(set) var isSearching = false
  @Published var isDesktopSettingsPresented = false
  /// Set when a native search result asks Library to reveal a row; Library
  /// consumes and clears it (Task 4).
  @Published var pendingLibraryRowKey: String?
  /// Residual round, N5: the browser destination to fall back to if
  /// `pendingLibraryRowKey` turns out to name a row the loaded Library page
  /// never fetched (filtered out, or simply not on the fetched page) —
  /// computed alongside the key, from the same hit, in `openSearchResult`.
  /// `LibraryView` opens it only when `LibraryBrowseModel.reveal` reports
  /// the row was not found; a successful reveal discards it unused.
  @Published var pendingLibraryRowFallbackPath: String?
  /// Paired with `pendingLibraryRowFallbackPath` — the instance web URL the
  /// path is relative to (`WebLinkOpener.url`'s `webUrl`), captured at the
  /// same time since `openSearchResult` is the only place that has it.
  @Published var pendingLibraryRowFallbackWebURL: String?

  // MARK: - Developer mode (Task 9, spec 3.6)

  /// Spec 3.6: "one switch, "Show developer tools", off by default,
  /// persisted per machine" — never per account, so signing out never
  /// resets it.
  @Published private(set) var isDeveloperModeEnabled: Bool
  /// Whether the one-shot window is currently showing its workspace. This is
  /// a LATCH, not a live recomputation: `oneShotWindowDidAppear()` sets it
  /// once, at appear time, and nothing else changes it until
  /// `oneShotWindowDidClose()` runs. Fix round 2, Important N1: the
  /// previous version had `OneShotRunWindowContent`'s body re-evaluate
  /// `keepsOneShotWindowOpen` continuously, so an open window's content
  /// blanked the instant a run finished with the switch off — the window
  /// (the NSWindow) survived per the I1 ruling, but its content did not,
  /// which defeated the ruling's actual point. Latching at appear means a
  /// later change to `isDeveloperModeEnabled` or `isRunningAgent` cannot
  /// retroactively hide an already-showing session. This is also the flag's
  /// production reader (fix round 2, Minor N3): `OneShotRunWindowContent`
  /// renders off it directly, and it is the only state the Developer menu's
  /// "One-shot run…" action and a real window close ultimately affect.
  @Published var isOneShotWindowOpen = false
  /// Backing store for the inspector toggle; the public property refuses to
  /// report `true` while the switch is off, so no path can leave a protocol
  /// surface visible to a non-developer.
  private var wantsChatInspector = false

  var isChatInspectorVisible: Bool {
    get { isDeveloperModeEnabled && wantsChatInspector }
    set {
      // Fix round 1, Minor 3: `ObservableObject`'s contract is
      // will-change-BEFORE-change; sending after mutating happened to work
      // only because SwiftUI reads the value on its next render pass.
      objectWillChange.send()
      wantsChatInspector = newValue
    }
  }

  var isDeveloperMenuVisible: Bool { isDeveloperModeEnabled }

  /// Whether a FRESH appearance of the one-shot window is currently
  /// ALLOWED — consulted only by `oneShotWindowDidAppear()` below, never to
  /// force-close an already-latched-open window. Fix round 1, Important 1
  /// (ruling): turning the switch off leaves an already-open window alone
  /// until the user closes it — including after an active run finishes —
  /// so this is deliberately independent of `isOneShotWindowOpen`.
  var keepsOneShotWindowOpen: Bool { isDeveloperModeEnabled || isRunningAgent }

  /// Called from the one-shot window's `onAppear` (`AgnesDesktopApp`).
  /// Decides ONCE whether this appearance may show the workspace, and
  /// latches that decision into `isOneShotWindowOpen` for the window body
  /// to render off — fix round 2, Important N1: lifting the decision here
  /// (rather than inlining it in the view) makes the whole state machine —
  /// refuse-and-clear, allow-and-latch, close-then-reopen — ordinary,
  /// headlessly testable unit work. Returns the same decision so the
  /// caller knows whether to dismiss the window.
  @discardableResult
  func oneShotWindowDidAppear() -> Bool {
    isOneShotWindowOpen = keepsOneShotWindowOpen
    return isOneShotWindowOpen
  }

  /// Called from the one-shot window's `onDisappear`. The only place the
  /// latch is cleared on a real, user-initiated close (Cmd+W, the red-dot
  /// button, Close from the Window menu) — fix round 1, Critical 3.
  func oneShotWindowDidClose() {
    isOneShotWindowOpen = false
  }

  func setDeveloperMode(_ enabled: Bool) {
    isDeveloperModeEnabled = enabled
    defaults.set(enabled, forKey: Self.developerModeKey)
    if !enabled {
      wantsChatInspector = false
      // Fix round 1, Important 1 (ruling): do NOT touch
      // `isOneShotWindowOpen` here — an already-open window (and any run in
      // it) is left alone until the user closes it themselves; only the
      // Developer menu disappears.
    }
  }

  #if DEBUG
    /// Test seam: flips `isRunningAgent` without going through a real CLI
    /// call, so `DeveloperModeTests` can exercise the "keeps the window
    /// open while a run is active" rule in isolation. Fix round 1, Minor 4:
    /// `isRunningAgent` is otherwise `private(set)` precisely so only the
    /// run pipeline can move it — gating these two mutators to debug builds
    /// keeps that guarantee in a shipped Release binary.
    func beginRunForTesting() { isRunningAgent = true }
    func finishRunForTesting() { isRunningAgent = false }
  #endif

  private static let railCollapsedKey = "agnesRailCollapsed"
  /// Spec 5.9's default page size for the rail's search popover.
  static let searchResultLimit = 20

  private static let executablePathKey = "agnesExecutablePath"
  private static let agentSlugKey = "agnesAgentSlug"
  /// Spec 3.6: the one UserDefaults key developer mode reads and writes —
  /// per machine, never namespaced by account.
  static let developerModeKey = "agnesDeveloperMode"
  private let cli: any AgnesCLIProviding
  /// Fix round 1, Important 2: injectable so tests never touch
  /// `UserDefaults.standard` (matching the pattern `AccountModel`/
  /// `RefreshCoordinator` already use for their own dependencies).
  private let defaults: any AppDefaultsProviding
  /// `private(set)`: the getter stays internal (default), so the rail, the
  /// user menu and every screen from Task 4 on can read the resolved
  /// executable — re-resolving it per view would let two screens disagree
  /// about which CLI they are talking to — but only this type can assign it.
  private(set) var executableURL: URL?
  private var activeRequestID: UUID?
  private var runTask: Task<Void, Never>?
  /// The one seam a test needs to keep `openSearchResult`'s browser path
  /// from actually launching a browser — production default punches
  /// through to `WebLinkOpener.open` (spec 5.6's own host/scheme/path
  /// guard); a test injects a recording closure instead. See
  /// `LinkOpeningGuardTests`, which fails the suite if any test file
  /// references `NSWorkspace` directly rather than using this seam.
  private let linkOpener: (String?, String) -> Void

  init(
    cli: any AgnesCLIProviding = AgnesCLIClient(),
    linkOpener: @escaping (String?, String) -> Void = { webUrl, path in
      WebLinkOpener.open(webUrl: webUrl, path: path)
    },
    defaults: any AppDefaultsProviding = UserDefaults.standard
  ) {
    self.cli = cli
    self.linkOpener = linkOpener
    self.defaults = defaults
    preferredExecutablePath = defaults.string(forKey: Self.executablePathKey) ?? ""
    agentSlug = defaults.string(forKey: Self.agentSlugKey) ?? ""
    isRailCollapsed = defaults.bool(forKey: Self.railCollapsedKey)
    isDeveloperModeEnabled = defaults.bool(forKey: Self.developerModeKey)
  }

  var resolvedExecutablePath: String? { executableURL?.path }

  var cliVersion: String? {
    guard case .ready(let version) = cliStatus else { return nil }
    return version
  }

  var selectedRun: AgentRunRecord? {
    guard let selectedRunID else { return runs.first }
    return runs.first(where: { $0.id == selectedRunID })
  }

  var activeRun: AgentRunRecord? {
    guard let activeRequestID else { return nil }
    return runs.first(where: { $0.id == activeRequestID })
  }

  var canRun: Bool {
    executableURL != nil
      && !agentSlug.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      && !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      && !isRunningAgent
  }

  var hasActiveCLICommand: Bool {
    isVerifyingCLI || isRunningAgent || isStoppingAgent || isLoadingAgentUsage
  }

  var agentRuntimeContract: String {
    let slug = agentSlug.trimmingCharacters(in: .whitespacesAndNewlines)
    let payload: [String: Any] = [
      "agent": ["slug": slug.isEmpty ? "<agent-slug>" : slug],
      "transport": [
        "executable": resolvedExecutablePath ?? "agnes",
        "mode": "isolated-one-shot",
        "format": "ag-ui-event-array",
      ],
      "invocation": [
        "arguments": [
          "chat", "--agent", slug.isEmpty ? "<agent-slug>" : slug, "--once", "<prompt>",
          "--json",
        ]
      ],
      "limitations": [
        "session_cleanup_is_best_effort_after_run",
        "no_agent_discovery_with_pat",
        "events_available_after_process_exit",
      ],
    ]
    guard
      let data = try? JSONSerialization.data(
        withJSONObject: payload,
        options: [.prettyPrinted, .sortedKeys]
      )
    else { return "{}" }
    return String(decoding: data, as: UTF8.self)
  }

  /// Resolves and verifies the configured CLI executable.
  func bootstrap() async {
    guard !isVerifyingCLI else { return }
    isVerifyingCLI = true
    defer { isVerifyingCLI = false }
    _ = await resolveAndVerifyExecutable()
  }

  /// Re-runs the same resolve-and-verify pass `bootstrap()` does — the
  /// Desktop settings "Check again" action (`SettingsView`). A distinct name
  /// for the same call, kept as a thin forward rather than a duplicated body
  /// (review fix round 1, Minor 12).
  func verifyCLI() async {
    await bootstrap()
  }

  // MARK: - Rail search (spec 5.9)

  /// Bumped by `invalidateWorkspace()`. A search stamps it when it starts
  /// and drops its own completion if it moved meanwhile, so hits (or an
  /// error) from the previous workspace never land in the new one.
  private var searchWorkspaceEpoch = 0

  func runSearch(executable: URL) async {
    let term = railSearchTerm.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !term.isEmpty else {
      searchResults = nil
      searchError = nil
      return
    }
    guard !isSearching else { return }
    let epoch = searchWorkspaceEpoch
    isSearching = true
    // Only the search that still owns the spinner may clear it: after a
    // workspace change the new workspace's own search may be running.
    defer { if epoch == searchWorkspaceEpoch { isSearching = false } }
    do {
      let results = try await cli.search(
        executable: executable, term: term, limit: Self.searchResultLimit)
      guard epoch == searchWorkspaceEpoch else { return }
      searchResults = results
      searchError = nil
    } catch {
      guard epoch == searchWorkspaceEpoch else { return }
      searchResults = nil
      searchError = error.localizedDescription
    }
  }

  /// External review S1: a workspace change (sign-out included) drops the
  /// rail search — the typed term, its hits, its error — and any pending
  /// Library reveal a hit had queued, synchronously, and fences off every
  /// search still in flight. `RefreshCoordinator.invalidateCaches()` calls
  /// this alongside every other cache it drops.
  func invalidateWorkspace() {
    searchWorkspaceEpoch += 1
    isSearching = false
    railSearchTerm = ""
    searchResults = nil
    searchError = nil
    pendingLibraryRowKey = nil
    pendingLibraryRowFallbackPath = nil
    pendingLibraryRowFallbackWebURL = nil
  }

  /// Final review, I6: native when the server said so, browser otherwise —
  /// the server's own `open` field (`_open_route`), decoded verbatim by
  /// `SearchResultRow.resolvedAction`, never a client-derived path table.
  /// Shares that same computed action with the popover's own glyph/disabled
  /// state so the two can never disagree.
  func openSearchResult(_ result: SearchResultRow, webUrl: String?) {
    switch result.resolvedAction {
    case .nativeLibrary(let key):
      pendingLibraryRowKey = key
      pendingLibraryRowFallbackPath = Self.libraryFallbackPath(for: result, key: key)
      pendingLibraryRowFallbackWebURL = webUrl
      selectedDestination = .library
    case .browser(let path):
      linkOpener(webUrl, path)
    case .none:
      break
    }
  }

  /// Residual round, N5: the browser destination for a native hit the
  /// Library page cannot reveal locally — mirrors the server's own
  /// `_result_web_path` (`app/api/knowledge_search.py`, verified read-only)
  /// field-for-field rather than inventing a route: a plugin hit reuses its
  /// own `marketplaceId`/`slug` (or `name`) to land on the exact curated
  /// marketplace page the server would compute, percent-encoded the same
  /// way (`quote(..., safe: "")`); any other kind falls back to the
  /// section-scoped Library deep link (`/library?section=<kind>`,
  /// `app/web/templates/library.html`'s own `OPEN_SEC` convention). Never
  /// the server's own `open.path` — that field is never sent alongside
  /// `open.native` (exactly one of the two is ever present), so this is the
  /// one case the client must derive itself, from data the server did send.
  private static let pathSegmentAllowed: CharacterSet = {
    var set = CharacterSet(charactersIn: "-_.~")
    set.formUnion(.alphanumerics)
    return set
  }()

  private static func libraryFallbackPath(for result: SearchResultRow, key: String) -> String {
    let kind = String(key.prefix(while: { $0 != ":" }))
    if kind == "plugin", let marketplaceId = result.marketplaceId,
      let name = result.slug ?? result.name,
      let encodedMarketplace = marketplaceId.addingPercentEncoding(
        withAllowedCharacters: pathSegmentAllowed),
      let encodedName = name.addingPercentEncoding(withAllowedCharacters: pathSegmentAllowed)
    {
      return "/marketplace/curated/\(encodedMarketplace)/\(encodedName)"
    }
    return "/library?section=\(kind)"
  }

  /// Consumed by `LibraryView` only when `LibraryBrowseModel.reveal` reports
  /// the row was not found on the loaded page (residual round, N5) —
  /// opens the fallback `openSearchResult` computed for that same hit.
  func openPendingLibraryFallback() {
    guard let path = pendingLibraryRowFallbackPath else { return }
    let webUrl = pendingLibraryRowFallbackWebURL
    pendingLibraryRowFallbackPath = nil
    pendingLibraryRowFallbackWebURL = nil
    linkOpener(webUrl, path)
  }

  /// Consumed by `LibraryView` when `reveal` DID find the row — discards
  /// the fallback it never needed.
  func discardPendingLibraryFallback() {
    pendingLibraryRowFallbackPath = nil
    pendingLibraryRowFallbackWebURL = nil
  }

  /// Agents "Chat" (Task 5 review, 14c): switches to the chat destination
  /// and opens a new conversation with the tapped agent. Pulled out of the
  /// button closure it used to live in (`AgentCardView`) so it is directly
  /// testable — a test can call this and assert both halves (the rail
  /// destination and `chat.openNew`'s effect) without a view.
  func openChat(agentSlug: String, chat: ChatModel) async {
    selectedDestination = .chat
    await chat.openNew(agentSlug: agentSlug)
  }

  func submitRun() {
    guard !isTerminating, canRun, let executable = executableURL else { return }

    let slug = agentSlug.trimmingCharacters(in: .whitespacesAndNewlines)
    let text = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
    let requestID = UUID()
    let record = AgentRunRecord(
      id: requestID,
      agentSlug: slug,
      prompt: text,
      startedAt: Date(),
      finishedAt: nil,
      state: .running,
      result: nil,
      errorMessage: nil
    )

    runs.insert(record, at: 0)
    selectedRunID = requestID
    runInspectorTab = .run
    activeRequestID = requestID
    isRunningAgent = true
    isStoppingAgent = false
    prompt = ""

    runTask = Task { [weak self, cli] in
      guard let self else { return }

      do {
        let result = try await cli.runAgent(
          executable: executable,
          requestID: requestID,
          agentSlug: slug,
          prompt: text
        )
        if self.isStoppingAgent {
          self.finishRun(
            requestID,
            state: .stopped,
            result: result,
            errorMessage: "Run stopped by you."
          )
        } else {
          let state: AgentRunRecord.State
          switch result.outcome {
          case .completed: state = .completed
          case .failed: state = .failed
          case .truncated: state = .truncated
          }
          self.finishRun(
            requestID,
            state: state,
            result: result,
            errorMessage: result.errorMessage
          )
        }
      } catch {
        self.finishRun(
          requestID,
          state: self.isStoppingAgent ? .stopped : .failed,
          result: nil,
          errorMessage: self.isStoppingAgent
            ? "Run stopped by you."
            : "Agnes CLI could not complete the run: \(error.localizedDescription)"
        )
      }

      if self.activeRequestID == requestID {
        self.activeRequestID = nil
      }
      self.isRunningAgent = false
      self.isStoppingAgent = false
      self.runTask = nil

      // Usage is an independent CLI read. A slow usage endpoint must not make
      // a completed run look active or leave its Stop button enabled.
      await self.refreshAgentUsage(for: slug, executable: executable)
    }
  }

  func stopRun() {
    guard let requestID = activeRequestID, isRunningAgent, !isStoppingAgent else { return }
    isStoppingAgent = true
    cli.cancel(requestID: requestID)
  }

  func selectRun(_ id: UUID) {
    guard runs.contains(where: { $0.id == id }) else { return }
    selectedRunID = id
    runInspectorTab = .run
  }

  func clearRuns() {
    guard !isRunningAgent else { return }
    runs = []
    selectedRunID = nil
    runInspectorTab = .agent
  }

  func refreshAgentUsage() async {
    guard let executable = executableURL else { return }
    let slug = agentSlug.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !slug.isEmpty else { return }
    await refreshAgentUsage(for: slug, executable: executable)
  }

  /// Latched synchronously by `TerminationCoordinator.beginTermination`,
  /// mirroring `ChatModel.beginTerminating()` — a one-shot run requested
  /// after termination has begun must never spawn (Task 9 deferred
  /// Important), regardless of how `submitRun()`'s caller is scheduled
  /// relative to the coordinator's own `Task`.
  private var isTerminating = false

  func beginTerminating() {
    isTerminating = true
  }

  /// Cancels an in-flight one-shot run and awaits its own task's completion
  /// rather than firing the cancel and moving on (Task 8 Minor 12, paired
  /// with `beginTerminating()` above): without the `await`, `runTask` could
  /// still be talking to the CLI process after `applicationShouldTerminate`
  /// has already replied `true`. `cli.cancel`/`cancelAll` (implemented by
  /// `SystemAgnesCLIProcessRunner`) now escalate SIGINT to bounded SIGTERM
  /// then SIGKILL on their own (re-review round 2, Important 1) — a run
  /// whose CLI ignores SIGINT no longer hangs this `await` (and therefore
  /// the whole quit) forever. `TerminationCoordinator` additionally bounds
  /// this whole call under its own single deadline, so even a bug in that
  /// escalation cannot hang the quit past the coordinator's own bound.
  func cancelForTermination() async {
    if let activeRequestID {
      isStoppingAgent = true
      cli.cancel(requestID: activeRequestID)
    }
    cli.cancelAll()
    await runTask?.value
  }

  private func resolveExecutable() -> URL? {
    let preferred = preferredExecutablePath.trimmingCharacters(in: .whitespacesAndNewlines)
    let resolved = ExecutableLocator.locate(preferredPath: preferred.isEmpty ? nil : preferred)
    executableURL = resolved
    return resolved
  }

  private func invalidateCLISelection() {
    executableURL = nil
    cliStatus = .idle
    agentUsage = nil
    agentUsageError = nil
  }

  private var cliUnavailableMessage: String {
    switch cliStatus {
    case .unavailable(let message): message
    case .idle, .checking, .ready:
      "Agnes CLI was not found. Choose its executable in Settings."
    }
  }

  private func resolveAndVerifyExecutable() async -> URL? {
    guard !isTerminating else { return nil }
    guard let executable = resolveExecutable() else {
      let message = "Agnes CLI was not found. Choose its executable in Settings."
      cliStatus = .unavailable(message)
      return nil
    }

    do {
      let version = try await cli.version(executable: executable)
      cliStatus = .ready(version: version)
      return executable
    } catch {
      cliStatus = .unavailable(error.localizedDescription)
      return nil
    }
  }

  private func finishRun(
    _ id: UUID,
    state: AgentRunRecord.State,
    result: AgentRunResult?,
    errorMessage: String?
  ) {
    guard let index = runs.firstIndex(where: { $0.id == id }) else { return }
    runs[index].finishedAt = Date()
    runs[index].state = state
    runs[index].result = result
    runs[index].errorMessage = errorMessage
  }

  private func refreshAgentUsage(for slug: String, executable: URL) async {
    // Re-review round 2, Important 1: `submitRun()`'s own `runTask` tail
    // calls this unconditionally once the run finishes — a run that
    // finishes normally (not cancelled) after `beginTerminating()` latched
    // would otherwise still spawn a fresh `agnes agent usage` child inside
    // the shutdown window, the same class of orphan finding 3 closed on the
    // chat side.
    guard !isTerminating else { return }
    guard !isLoadingAgentUsage else { return }
    isLoadingAgentUsage = true
    agentUsageError = nil
    defer { isLoadingAgentUsage = false }

    do {
      let usage = try await cli.agentUsage(executable: executable, agentSlug: slug)
      if agentSlug.trimmingCharacters(in: .whitespacesAndNewlines) == slug {
        agentUsage = usage
      }
    } catch {
      if agentSlug.trimmingCharacters(in: .whitespacesAndNewlines) == slug {
        agentUsageError = error.localizedDescription
      }
    }
  }
}
