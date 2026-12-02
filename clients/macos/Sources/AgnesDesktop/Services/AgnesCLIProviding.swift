import AgnesCore
import Foundation

/// The subprocess boundary used by the desktop UI.
///
/// Commands are deliberately narrow and use JSON-capable Agnes CLI commands
/// only. The UI never reads the Agnes token or calls the server directly.
public protocol AgnesCLIProviding: Sendable {
  func version(executable: URL) async throws -> String
  func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage
  func runAgent(
    executable: URL,
    requestID: UUID,
    agentSlug: String,
    prompt: String
  ) async throws -> AgentRunResult
  func cancel(requestID: UUID)
  func cancelAll()
  /// `agnes chat sessions [--archived|--all] [--limit N] [--cursor C] --json`
  /// (spec 5.3). `scope` picks at most one of `--archived`/`--all`; `.active`
  /// sends neither.
  func listChatSessions(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> [ConversationRow]
  /// Same call, but surfaces the server's `next_cursor` for a caller that
  /// pages ("Load more" — `ChatsBrowseModel`). `listChatSessions` above
  /// stays the simple form for callers that only ever want one page merged
  /// locally (the rail, the dashboard).
  func listChatSessionsPage(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> ConversationPage
  func listAgents(executable: URL) async throws -> [AgentRow]

  // Account and session (spec 5.5, 5.8)
  func whoami(executable: URL) async throws -> AccountIdentity
  func status(executable: URL) async throws -> CLIStatusReport
  func authStatus(executable: URL) async throws -> AuthStatus
  func authLogin(executable: URL, target: SignInTarget?) async throws
  func authLogout(executable: URL) async throws -> AuthLogoutResult
  func profileList(executable: URL) async throws -> CLIProfileList

  // Library (spec 5.1, 5.2, 5.10)
  func libraryList(executable: URL, query: LibraryQuery) async throws -> LibraryModel
  func libraryShow(executable: URL, kind: String, id: String) async throws -> LibraryDetail
  func libraryAdd(executable: URL, kind: String, id: String) async throws -> LibraryRow
  func libraryRemove(executable: URL, kind: String, id: String) async throws -> LibraryRow
  func libraryUpload(executable: URL, file: URL) async throws -> LibraryRow

  // Chat surfaces (spec 5.3, 5.4)
  func chatSuggestions(executable: URL) async throws -> [ChatSuggestion]
  func conversationFiles(executable: URL, conversationID: String) async throws -> [ConversationFile]
  /// Same call, also surfacing whether the listing was truncated
  /// server-side (`SessionFilesResponse.truncated`) —
  /// `conversationFiles` above stays the simple form for callers that
  /// never needed the flag.
  func conversationFilesPage(executable: URL, conversationID: String) async throws
    -> ConversationFilesPage
  func downloadConversationFile(
    executable: URL, conversationID: String, fileID: String, to destination: URL
  ) async throws
  func chatTranscriptMarkdown(executable: URL, conversationID: String) async throws -> String
  func chatTranscriptMessages(executable: URL, conversationID: String) async throws
    -> [ChatTranscriptMessage]
  func pinConversation(executable: URL, conversationID: String, pinned: Bool) async throws
    -> ConversationRow
  func renameConversation(executable: URL, conversationID: String, title: String) async throws
    -> ConversationRow
  func setConversationArchived(executable: URL, conversationID: String, archived: Bool) async throws
    -> ConversationRow
  func deleteConversation(executable: URL, conversationID: String, permanent: Bool) async throws

  // Agents and search (spec 5.7, 5.9)
  func agentCards(executable: URL) async throws -> [AgentCard]
  func chatHelpText(executable: URL) async throws -> String
  func search(executable: URL, term: String, limit: Int) async throws -> SearchResponse

  func commandAvailable(executable: URL, path: [String]) async throws -> Bool
  func agentConversations(executable: URL) async throws -> [AgentConversationRow]
  func agentThreads(executable: URL, agentSlug: String, closed: Bool, cursor: String?) async throws
    -> AgentThreadPage
  func createTopic(executable: URL, agentSlug: String, title: String) async throws -> AgentThreadRow
  func renameTopic(executable: URL, topicID: String, title: String) async throws
  func setTopicClosed(executable: URL, topicID: String, closed: Bool) async throws
  func markThreadRead(executable: URL, target: AgentThreadTarget, seq: Int) async throws
  func notifications(executable: URL, section: InboxSection, before: String?, limit: Int)
    async throws -> NotificationPage
  func notificationCounts(executable: URL) async throws -> NotificationCounts
  func markNotificationRead(executable: URL, id: String) async throws
  func markNotificationUnread(executable: URL, id: String) async throws
  func markAllNotificationsRead(executable: URL, section: InboxSection) async throws
  func markNotificationsSeen(executable: URL) async throws
  func standingInstructions(executable: URL, agentSlug: String) async throws
    -> StandingInstructionList
  func addStandingInstruction(executable: URL, agentSlug: String, text: String) async throws
    -> StandingInstructionChange
  func editStandingInstruction(executable: URL, agentSlug: String, instructionID: String, text: String)
    async throws -> StandingInstructionChange
  func removeStandingInstruction(executable: URL, agentSlug: String, instructionID: String)
    async throws -> StandingInstructionChange
  func undoStandingInstruction(executable: URL, agentSlug: String, revisionID: String) async throws

  func commandHelpText(executable: URL, path: [String]) async throws -> String
  func artifactList(executable: URL, query: ArtifactQuery) async throws -> ArtifactPage
  func artifactShow(executable: URL, id: String) async throws -> ArtifactDetail
  func artifactVersions(executable: URL, id: String) async throws -> [ArtifactVersionRow]
  func artifactComments(executable: URL, id: String) async throws -> ArtifactComments
  func postArtifactComment(executable: URL, id: String, body: String, thread: String?) async throws
  func artifactText(executable: URL, id: String) async throws -> ArtifactText
  func artifactDefaultWatchChannel(executable: URL) async throws -> String?
  func watchArtifact(executable: URL, id: String, channelID: String) async throws
  func artifactWatchIDs(executable: URL, id: String) async throws -> [String]
  func unwatchArtifact(executable: URL, id: String, watchID: String) async throws
  func channelRail(executable: URL) async throws -> [ChannelRailRow]
  func channelShow(executable: URL, channelID: String) async throws -> ChannelDetail
  func channelThreads(executable: URL, channelID: String, includeClosed: Bool) async throws
    -> [ChannelThread]
  func channelMembers(executable: URL, channelID: String) async throws -> [ChannelMember]
  func createChannelThread(executable: URL, channelID: String, title: String) async throws
    -> ChannelThread
  func setChannelThreadClosed(executable: URL, threadID: String, closed: Bool) async throws
    -> ChannelThread
  func channelMessages(executable: URL, threadID: String, afterSeq: Int, limit: Int) async throws
    -> ChannelMessagePage
  func postChannelMessage(
    executable: URL, threadID: String, text: String, ask: Bool, viaFile: Bool
  ) async throws
    -> ChannelPostResult
  func markChannelThreadRead(executable: URL, threadID: String, seq: Int) async throws
    -> ChannelReadResult
  func channelTurn(executable: URL, turnID: String, stop: Bool) async throws -> ChannelTurn
}

public struct SignInTarget: Equatable, Sendable {
  public let server: InstanceOrigin
  public let profile: String?
  public let replace: Bool

  public init(server: InstanceOrigin, profile: String?, replace: Bool) {
    self.server = server
    self.profile = profile
    self.replace = replace
  }
}

extension AgnesCLIProviding {
  public func authLogin(executable: URL) async throws {
    try await authLogin(executable: executable, target: nil)
  }

  /// The one place `version(executable:)`'s raw text crosses into
  /// `AgnesCLIVersion`/`CLIRequirements`, so a change to the CLI's
  /// `--version` banner is exercised by a test that runs the real string
  /// through both parses, not just literals fed to
  /// `AgnesCLIVersion.init?(_:)` directly. `nil` (an unparsable banner) is
  /// the same "not satisfied" signal `CLIRequirements.isSatisfied` already
  /// treats as too old.
  public func cliVersion(executable: URL) async throws -> AgnesCLIVersion? {
    AgnesCLIVersion(try await version(executable: executable))
  }
}

public enum AgnesCLIError: Error, LocalizedError, Equatable, Sendable {
  case commandFailed(exitCode: Int32, standardError: String)
  case invalidJSON(String)
  case outputLimitExceeded(stream: String, limitBytes: Int)
  /// A structured CLI failure: the command printed `{"error": "<code>",
  /// "message": "..."}` on stderr (or stdout) and exited non-zero.
  case typed(code: String, message: String)

  public var errorDescription: String? {
    switch self {
    case .commandFailed(let exitCode, let standardError):
      let detail = standardError.trimmingCharacters(in: .whitespacesAndNewlines)
      return detail.isEmpty
        ? "Agnes CLI exited with status \(exitCode)."
        : "Agnes CLI exited with status \(exitCode): \(detail)"
    case .invalidJSON(let message):
      return "Agnes CLI returned invalid JSON: \(message)"
    case .outputLimitExceeded(let stream, let limitBytes):
      return
        "Agnes CLI \(stream) exceeded the desktop safety limit of \(limitBytes.formatted()) bytes."
    case .typed(_, let message):
      return message
    }
  }

  /// Spec 5.8: one signed-out state for both codes.
  public var isAuthenticationFailure: Bool {
    guard case .typed(let code, _) = self else { return false }
    return code == AgnesCLIError.notSignedInCode || code == AgnesCLIError.credentialExpiredCode
  }

  public var isCredentialRejected: Bool {
    guard case .typed(let code, _) = self else { return false }
    return code == AgnesCLIError.credentialRejectedCode
  }

  /// Spec 8: a missing command renders the "Update the Agnes CLI" state for
  /// that surface only.
  public var isCommandUnavailable: Bool {
    guard case .typed(let code, _) = self else { return false }
    return code == AgnesCLIError.commandUnavailableCode
  }

  static let notSignedInCode = "not_signed_in"
  static let credentialExpiredCode = "credential_expired"
  static let credentialRejectedCode = "credential_rejected"
  /// Synthesised locally (the CLI has no such code): an argument parser that
  /// rejects the subcommand means this CLI predates the command.
  static let commandUnavailableCode = "command_unavailable"
}

/// Concrete CLI adapter. It invokes executable URLs with argument arrays, so
/// a prompt is always one argument and can never be interpreted as shell code.
public final class AgnesCLIClient: AgnesCLIProviding, @unchecked Sendable {
  private let runner: any AgnesCLIProcessRunning
  private let log: CLIInvocationLog
  private let profiles: CLIProfileSelection

  public init() {
    runner = SystemAgnesCLIProcessRunner()
    log = .shared
    profiles = .shared
  }

  init(
    runner: any AgnesCLIProcessRunning, log: CLIInvocationLog = .shared,
    profiles: CLIProfileSelection = .shared
  ) {
    self.runner = runner
    self.log = log
    self.profiles = profiles
  }

  public func version(executable: URL) async throws -> String {
    let output = try await run(executable: executable, arguments: ["--version"], profile: .unbound)
    return output.standardOutput.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  public func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage {
    let output = try await run(
      executable: executable,
      arguments: ["agent", "usage", agentSlug, "--json"]
    )
    return try AgnesCLIOutputParser.parseAgentUsage(output.standardOutput)
  }

  public func runAgent(
    executable: URL,
    requestID: UUID,
    agentSlug: String,
    prompt: String
  ) async throws -> AgentRunResult {
    let arguments = CLIProfileSelection.bound(
      ["chat", "--agent", agentSlug, "--once", prompt, "--json"], to: profiles.current)
    let token = log.begin(arguments: arguments)
    let output: AgnesCLIProcessOutput
    do {
      output = try await runner.run(
        requestID: requestID,
        executable: executable,
        arguments: arguments,
        environment: [
          "NO_COLOR": "1",
          "AGNES_NO_UPDATE_CHECK": "1",
        ]
      )
    } catch {
      log.finish(
        token, outcome: error is CancellationError ? .cancelled : .failed, exitStatus: nil,
        standardError: error.localizedDescription)
      throw error
    }
    log.finish(
      token, outcome: output.exitCode == 0 ? .ok : .failed, exitStatus: output.exitCode,
      standardOutputBytes: output.standardOutput.utf8.count,
      standardError: output.standardError)
    if output.standardOutputTruncated {
      return AgentRunResult(
        outcome: .truncated,
        answer: "",
        events: [],
        rawEventsJSON: output.standardOutput,
        errorMessage: AgnesCLIError.outputLimitExceeded(
          stream: "standard output",
          limitBytes: SystemAgnesCLIProcessRunner.defaultStandardOutputLimit
        ).localizedDescription
      )
    }
    if output.standardErrorTruncated {
      throw AgnesCLIError.outputLimitExceeded(
        stream: "standard error",
        limitBytes: SystemAgnesCLIProcessRunner.defaultStandardErrorLimit
      )
    }
    do {
      let result = try AgnesCLIOutputParser.parseAgentRun(output.standardOutput)
      if output.exitCode != 0, result.outcome == .completed {
        throw AgnesCLIError.commandFailed(
          exitCode: output.exitCode,
          standardError: output.standardError
        )
      }
      return result
    } catch {
      guard output.exitCode != 0 else { throw error }
      throw AgnesCLIError.commandFailed(
        exitCode: output.exitCode,
        standardError: output.standardError
      )
    }
  }

  public func cancel(requestID: UUID) {
    runner.cancel(requestID: requestID)
  }

  public func cancelAll() {
    runner.cancelAll()
  }

  static func listChatSessionsArguments(
    scope: ChatSessionScope, limit: Int?, cursor: String?
  ) -> [String] {
    var arguments = ["chat", "sessions"]
    switch scope {
    case .active: break
    case .archived: arguments.append("--archived")
    case .all: arguments.append("--all")
    }
    if let limit {
      // A non-positive limit is a caller bug, not a
      // value to silently rewrite into something else the caller never
      // asked for.
      precondition(limit > 0, "listChatSessions(limit:) must be positive, got \(limit)")
      arguments.append(contentsOf: ["--limit", String(limit)])
    }
    if let cursor {
      arguments.append(contentsOf: ["--cursor", cursor])
    }
    arguments.append("--json")
    return arguments
  }

  public func listChatSessions(
    executable: URL, scope: ChatSessionScope = .active, limit: Int? = nil, cursor: String? = nil
  ) async throws -> [ConversationRow] {
    let arguments = Self.listChatSessionsArguments(scope: scope, limit: limit, cursor: cursor)
    let output = try await run(executable: executable, arguments: arguments)
    return try AgnesCLIOutputParser.parseChatSessions(output.standardOutput)
  }

  /// Identical call, decoded with `next_cursor` preserved — see
  /// the protocol doc comment.
  public func listChatSessionsPage(
    executable: URL, scope: ChatSessionScope = .active, limit: Int? = nil, cursor: String? = nil
  ) async throws -> ConversationPage {
    let arguments = Self.listChatSessionsArguments(scope: scope, limit: limit, cursor: cursor)
    let output = try await run(executable: executable, arguments: arguments)
    return try AgnesCLIOutputParser.parseChatSessionsPage(output.standardOutput)
  }

  public func listAgents(executable: URL) async throws -> [AgentRow] {
    let output = try await run(executable: executable, arguments: ["agent", "list", "--json"])
    return try AgnesCLIOutputParser.parseAgents(output.standardOutput)
  }

  public func whoami(executable: URL) async throws -> AccountIdentity {
    let output = try await run(executable: executable, arguments: ["whoami", "--json"])
    return try AgnesCLIOutputParser.parseWhoami(output.standardOutput)
  }

  public func status(executable: URL) async throws -> CLIStatusReport {
    let output = try await run(executable: executable, arguments: ["status", "--json"])
    return try AgnesCLIOutputParser.parseStatus(output.standardOutput)
  }

  public func authStatus(executable: URL) async throws -> AuthStatus {
    let output = try await run(executable: executable, arguments: ["auth", "status", "--json"])
    return try AgnesCLIOutputParser.parseAuthStatus(output.standardOutput)
  }

  /// Browser-based; the CLI owns the whole flow and the desktop never sees a
  /// token. It returns when the CLI process exits.
  public func authLogin(executable: URL, target: SignInTarget?) async throws {
    _ = try await run(
      executable: executable, arguments: Self.authLoginArguments(target),
      profile: target?.profile.map(CLIProfileBinding.named) ?? .active)
  }

  static func authLoginArguments(_ target: SignInTarget?) -> [String] {
    var arguments = ["auth", "login"]
    guard let target else { return arguments }
    arguments += ["--server", target.server.canonical]
    if target.replace { arguments.append("--replace") }
    return arguments
  }

  public func profileList(executable: URL) async throws -> CLIProfileList {
    let output = try await run(
      executable: executable, arguments: ["profile", "list", "--json"], profile: .unbound)
    return try AgnesCLIOutputParser.decode(CLIProfileList.self, from: output.standardOutput)
  }

  public func authLogout(executable: URL) async throws -> AuthLogoutResult {
    let output = try await run(executable: executable, arguments: ["auth", "logout", "--json"])
    return try AgnesCLIOutputParser.parseAuthLogout(output.standardOutput)
  }

  public func libraryList(executable: URL, query: LibraryQuery) async throws -> LibraryModel {
    let output = try await run(
      executable: executable, arguments: Self.libraryListArguments(query))
    return try AgnesCLIOutputParser.parseLibraryList(output.standardOutput)
  }

  static func libraryListArguments(_ query: LibraryQuery) -> [String] {
    var arguments = ["library", "list"]
    if let tab = query.tab { arguments += ["--tab", tab] }
    if let section = query.section { arguments += ["--section", section] }
    if let term = query.query?.trimmingCharacters(in: .whitespacesAndNewlines), !term.isEmpty {
      arguments += ["--query", term]
    }
    // `cli/commands/library.py`'s `--filter` is a repeatable `list[str]`
    // option, forwarded verbatim as repeated query params — never
    // comma-separated. A joined value like `"kind=plugin,not_added"` is
    // read whole as the kind (`"plugin,not_added"`), which
    // `_validate_filter_token` does not recognize, so ticking a kind AND
    // "Not added yet" together turned a working list into a hard error.
    // One `--filter <token>` pair per filter, sorted for a deterministic
    // argument array.
    for filter in query.filters.sorted(by: { $0.cliValue < $1.cliValue }) {
      arguments += ["--filter", filter.cliValue]
    }
    if let sort = query.sort { arguments += ["--sort", sort.rawValue] }
    if query.inStack { arguments.append("--in-stack") }
    if let limit = query.limit {
      precondition(limit > 0, "libraryList(limit:) must be positive, got \(limit)")
      arguments += ["--limit", String(limit)]
    }
    if let cursor = query.cursor { arguments += ["--cursor", cursor] }
    arguments.append("--json")
    return arguments
  }

  public func libraryShow(executable: URL, kind: String, id: String) async throws -> LibraryDetail {
    let output = try await run(
      executable: executable, arguments: ["library", "show", kind, id, "--json"])
    return try AgnesCLIOutputParser.parseLibraryDetail(output.standardOutput)
  }

  public func libraryAdd(executable: URL, kind: String, id: String) async throws -> LibraryRow {
    let output = try await run(
      executable: executable, arguments: ["library", "add", kind, id, "--json"])
    return try AgnesCLIOutputParser.parseLibraryRow(output.standardOutput)
  }

  public func libraryRemove(executable: URL, kind: String, id: String) async throws -> LibraryRow {
    let output = try await run(
      executable: executable, arguments: ["library", "remove", kind, id, "--json"])
    return try AgnesCLIOutputParser.parseLibraryRow(output.standardOutput)
  }

  public func libraryUpload(executable: URL, file: URL) async throws -> LibraryRow {
    let output = try await run(
      executable: executable, arguments: ["library", "upload", file.path, "--json"])
    return try AgnesCLIOutputParser.parseLibraryRow(output.standardOutput)
  }

  public func chatSuggestions(executable: URL) async throws -> [ChatSuggestion] {
    let output = try await run(
      executable: executable, arguments: ["chat", "suggestions", "--json"])
    return try AgnesCLIOutputParser.parseChatSuggestions(output.standardOutput)
  }

  public func conversationFiles(executable: URL, conversationID: String) async throws
    -> [ConversationFile]
  {
    let output = try await run(
      executable: executable, arguments: ["chat", "sessions", "files", conversationID, "--json"])
    return try AgnesCLIOutputParser.parseConversationFiles(output.standardOutput)
  }

  public func conversationFilesPage(executable: URL, conversationID: String) async throws
    -> ConversationFilesPage
  {
    let output = try await run(
      executable: executable, arguments: ["chat", "sessions", "files", conversationID, "--json"])
    return try AgnesCLIOutputParser.parseConversationFilesPage(output.standardOutput)
  }

  /// `cli/commands/chat.py::chat_sessions_files_download` refuses with the
  /// typed error `file_exists` when `destination` already exists and
  /// `--force` was not passed. Always sent here — the `NSSavePanel` the
  /// desktop drives `destination` from has already asked the user to
  /// confirm replacing an existing file (verified: a save panel does not
  /// return `.OK` for an existing path without that confirmation), so this
  /// call site's own consent step already happened; forwarding `--force`
  /// unconditionally is what makes it actually take effect instead of
  /// failing with CLI advice ("Use --force…") a GUI user has no way to act
  /// on.
  public func downloadConversationFile(
    executable: URL, conversationID: String, fileID: String, to destination: URL
  ) async throws {
    _ = try await run(
      executable: executable,
      arguments: [
        "chat", "sessions", "files", "download", conversationID, fileID, "--to", destination.path,
        "--force",
      ])
  }

  /// Deliberately not `--json`: spec 5.3 defines the human output as "the
  /// markdown layout the web's Copy transcript produces", so the clipboard
  /// takes that rendering verbatim and the layout keeps one owner. The
  /// `--json` messages are available separately for structured use.
  ///
  /// Spec 5.3 also says the transcript is "never capped", but this call still
  /// goes through the shared `run(executable:arguments:)` and its
  /// `SystemAgnesCLIProcessRunner.defaultStandardOutputLimit` (8 MiB) stdout
  /// guard like every other command. That is an intentional desktop-side
  /// ceiling, not an oversight: a transcript exceeding it fails cleanly with
  /// `AgnesCLIError.outputLimitExceeded` rather than truncating silently, and
  /// 8 MiB of rendered markdown is not a realistic single conversation.
  public func chatTranscriptMarkdown(executable: URL, conversationID: String) async throws -> String {
    let output = try await run(
      executable: executable, arguments: ["chat", "transcript", conversationID])
    return output.standardOutput
  }

  public func chatTranscriptMessages(executable: URL, conversationID: String) async throws
    -> [ChatTranscriptMessage]
  {
    let output = try await run(
      executable: executable, arguments: ["chat", "transcript", conversationID, "--json"])
    return try AgnesCLIOutputParser.parseTranscriptMessages(output.standardOutput)
  }

  public func pinConversation(executable: URL, conversationID: String, pinned: Bool) async throws
    -> ConversationRow
  {
    let verb = pinned ? "pin" : "unpin"
    let output = try await run(
      executable: executable, arguments: ["chat", "sessions", verb, conversationID, "--json"])
    return try AgnesCLIOutputParser.parseConversationRow(output.standardOutput)
  }

  public func renameConversation(executable: URL, conversationID: String, title: String) async throws
    -> ConversationRow
  {
    // `--` ends option parsing: the title is free user text, and Click reads
    // a title like "-draft" as an unknown option ("No such option: -d").
    let output = try await run(
      executable: executable,
      arguments: ["chat", "sessions", "rename", "--json", "--", conversationID, title])
    return try AgnesCLIOutputParser.parseConversationRow(output.standardOutput)
  }

  public func setConversationArchived(
    executable: URL, conversationID: String, archived: Bool
  ) async throws -> ConversationRow {
    let verb = archived ? "archive" : "unarchive"
    let output = try await run(
      executable: executable, arguments: ["chat", "sessions", verb, conversationID, "--json"])
    return try AgnesCLIOutputParser.parseConversationRow(output.standardOutput)
  }

  public func deleteConversation(executable: URL, conversationID: String, permanent: Bool)
    async throws
  {
    var arguments = ["chat", "sessions", "delete", conversationID]
    if permanent { arguments.append("--permanent") }
    arguments.append("--json")
    _ = try await run(executable: executable, arguments: arguments)
  }

  public func chatHelpText(executable: URL) async throws -> String {
    try await run(executable: executable, arguments: ["chat", "--help"]).standardOutput
  }

  public func agentCards(executable: URL) async throws -> [AgentCard] {
    let output = try await run(executable: executable, arguments: ["agent", "list", "--json"])
    return try AgnesCLIOutputParser.parseAgentCards(output.standardOutput)
  }

  public func search(executable: URL, term: String, limit: Int) async throws -> SearchResponse {
    precondition(limit > 0, "search(limit:) must be positive, got \(limit)")
    // Options first, then `--`, then the term. `agnes search` is a Typer
    // callback group (`cli/commands/search.py`, `invoke_without_command`),
    // and a Click group stops parsing at its first positional: the old
    // `search <term> --limit N --json` left QUERY unset and failed with
    // "Missing argument 'QUERY'" on the real CLI. `--` also keeps a term that
    // starts with "-" from being read as an option.
    let output = try await run(
      executable: executable,
      arguments: ["search", "--limit", String(limit), "--json", "--", term])
    return try AgnesCLIOutputParser.parseSearch(output.standardOutput)
  }

  public func commandAvailable(executable: URL, path: [String]) async throws -> Bool {
    let output: AgnesCLIProcessOutput
    do {
      output = try await run(executable: executable, arguments: path + ["--help"])
    } catch AgnesCLIError.typed(let code, let message)
      where code == AgnesCLIError.commandUnavailableCode && message.contains("No such command")
    {
      return false
    }
    let usageLines = output.standardOutput.split(separator: "\n").filter { $0.contains("Usage:") }
    let usage = " " + path.joined(separator: " ") + " "
    if usageLines.contains(where: { ($0 + " ").contains(usage) }) { return true }
    if usageLines.contains(where: { $0.contains(" _repl ") }) { return false }
    throw AgnesCLIError.typed(
      code: Self.probeInconclusiveCode, message: "The help output named no command.")
  }

  static let probeInconclusiveCode = "probe_inconclusive"

  public func agentConversations(executable: URL) async throws -> [AgentConversationRow] {
    let output = try await run(
      executable: executable, arguments: ["chat", "conversations", "--json"])
    return try AgnesCLIOutputParser.parseAgentConversations(output.standardOutput)
  }

  public func agentThreads(
    executable: URL, agentSlug: String, closed: Bool, cursor: String?
  ) async throws -> AgentThreadPage {
    var arguments = ["chat", "topics"]
    if closed { arguments.append("--closed") }
    if let cursor { arguments += ["--cursor", cursor] }
    arguments += ["--json", "--", agentSlug]
    let output = try await run(executable: executable, arguments: arguments)
    return try AgnesCLIOutputParser.parseAgentThreads(output.standardOutput)
  }

  public func createTopic(executable: URL, agentSlug: String, title: String) async throws
    -> AgentThreadRow
  {
    let output = try await run(
      executable: executable,
      arguments: ["chat", "topic", "new", "--json", "--", agentSlug, title])
    return try AgnesCLIOutputParser.parseAgentThread(output.standardOutput)
  }

  public func renameTopic(executable: URL, topicID: String, title: String) async throws {
    _ = try await run(
      executable: executable,
      arguments: ["chat", "topic", "rename", "--json", "--", topicID, title])
  }

  public func setTopicClosed(executable: URL, topicID: String, closed: Bool) async throws {
    _ = try await run(
      executable: executable,
      arguments: ["chat", "topic", closed ? "close" : "reopen", "--json", "--", topicID])
  }

  public func markThreadRead(executable: URL, target: AgentThreadTarget, seq: Int) async throws {
    precondition(seq >= 0, "markThreadRead(seq:) must not be negative, got \(seq)")
    let arguments: [String]
    switch target {
    case .main(let slug):
      arguments = ["chat", "conversation", "read", "--seq", String(seq), "--json", "--", slug]
    case .topic(let topicID):
      arguments = ["chat", "topic", "read", "--seq", String(seq), "--json", "--", topicID]
    }
    _ = try await run(executable: executable, arguments: arguments)
  }

  public func notifications(
    executable: URL, section: InboxSection, before: String?, limit: Int
  ) async throws -> NotificationPage {
    precondition(limit > 0, "notifications(limit:) must be positive, got \(limit)")
    var arguments = ["notifications", "list", section.cliFlag, "--limit", String(limit)]
    if let before { arguments += ["--before", before] }
    arguments.append("--json")
    let output = try await run(executable: executable, arguments: arguments)
    return try AgnesCLIOutputParser.parseNotifications(output.standardOutput)
  }

  public func notificationCounts(executable: URL) async throws -> NotificationCounts {
    let output = try await run(
      executable: executable, arguments: ["notifications", "count", "--json"])
    return NotificationCounts.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func markNotificationRead(executable: URL, id: String) async throws {
    _ = try await run(
      executable: executable, arguments: ["notifications", "read", "--json", "--", id])
  }

  public func markNotificationUnread(executable: URL, id: String) async throws {
    _ = try await run(
      executable: executable, arguments: ["notifications", "unread", "--json", "--", id])
  }

  public func markAllNotificationsRead(executable: URL, section: InboxSection) async throws {
    _ = try await run(
      executable: executable,
      arguments: ["notifications", "read", "--all", section.cliFlag, "--json"])
  }

  public func markNotificationsSeen(executable: URL) async throws {
    _ = try await run(executable: executable, arguments: ["notifications", "seen", "--json"])
  }

  public func standingInstructions(executable: URL, agentSlug: String) async throws
    -> StandingInstructionList
  {
    let output = try await run(
      executable: executable,
      arguments: ["agent", "instructions", "list", "--json", "--", agentSlug])
    return StandingInstructionList.decode(
      try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func addStandingInstruction(executable: URL, agentSlug: String, text: String) async throws
    -> StandingInstructionChange
  {
    let output = try await run(
      executable: executable,
      arguments: ["agent", "instructions", "add", "--json", "--", agentSlug, text])
    return try AgnesCLIOutputParser.parseInstructionChange(output.standardOutput)
  }

  public func editStandingInstruction(
    executable: URL, agentSlug: String, instructionID: String, text: String
  ) async throws -> StandingInstructionChange {
    let output = try await run(
      executable: executable,
      arguments: ["agent", "instructions", "edit", "--json", "--", agentSlug, instructionID, text])
    return try AgnesCLIOutputParser.parseInstructionChange(output.standardOutput)
  }

  public func removeStandingInstruction(
    executable: URL, agentSlug: String, instructionID: String
  ) async throws -> StandingInstructionChange {
    let output = try await run(
      executable: executable,
      arguments: ["agent", "instructions", "remove", "--json", "--", agentSlug, instructionID])
    return try AgnesCLIOutputParser.parseInstructionChange(output.standardOutput)
  }

  public func undoStandingInstruction(executable: URL, agentSlug: String, revisionID: String)
    async throws
  {
    _ = try await run(
      executable: executable,
      arguments: ["agent", "instructions", "undo", "--json", "--", agentSlug, revisionID])
  }

  public func commandHelpText(executable: URL, path: [String]) async throws -> String {
    try await run(executable: executable, arguments: path + ["--help"]).standardOutput
  }

  public func artifactList(executable: URL, query: ArtifactQuery) async throws -> ArtifactPage {
    let output = try await run(executable: executable, arguments: query.cliArguments)
    return try ArtifactPage.decode(AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func artifactShow(executable: URL, id: String) async throws -> ArtifactDetail {
    let output = try await run(
      executable: executable, arguments: ["artifact", "show", "--json", "--", id])
    return try ArtifactDetail.decode(AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func artifactVersions(executable: URL, id: String) async throws -> [ArtifactVersionRow] {
    let output = try await run(
      executable: executable, arguments: ["artifact", "versions", "--json", "--", id])
    return ArtifactVersionRow.decodeList(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func artifactComments(executable: URL, id: String) async throws -> ArtifactComments {
    let output = try await run(
      executable: executable, arguments: ["artifact", "comments", "--json", "--", id])
    return ArtifactComments.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func postArtifactComment(executable: URL, id: String, body: String, thread: String?)
    async throws
  {
    let file = try PrivateTemporaryFile(contents: Data(body.utf8), suffix: ".md")
    defer { file.remove() }
    var arguments = ["artifact", "comment", "--file", file.url.path]
    if let thread { arguments += ["--thread", thread] }
    arguments += ["--json", "--", id]
    _ = try await run(executable: executable, arguments: arguments)
  }

  public func artifactText(executable: URL, id: String) async throws -> ArtifactText {
    let output = try await run(
      executable: executable,
      arguments: ["artifact", "read", "--limit", "200000", "--json", "--", id])
    return ArtifactText.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func artifactDefaultWatchChannel(executable: URL) async throws -> String? {
    let output = try await run(
      executable: executable, arguments: ["artifact", "channel", "list", "--json"])
    let value = try AgnesCLIOutputParser.parseValue(output.standardOutput)
    guard let id = value["default_channel_id"]?.stringValue, !id.isEmpty else { return nil }
    return id
  }

  public func watchArtifact(executable: URL, id: String, channelID: String) async throws {
    _ = try await run(
      executable: executable,
      arguments: [
        "artifact", "watch", "add", "--channel", channelID, "--events", "version,comment", "--json",
        "--", id,
      ])
  }

  public func artifactWatchIDs(executable: URL, id: String) async throws -> [String] {
    let output = try await run(
      executable: executable, arguments: ["artifact", "watch", "list", "--json", "--", id])
    let value = try AgnesCLIOutputParser.parseValue(output.standardOutput)
    return (value["data"]?.arrayValue ?? []).compactMap { $0["id"]?.stringValue }
  }

  public func unwatchArtifact(executable: URL, id: String, watchID: String) async throws {
    _ = try await run(
      executable: executable, arguments: ["artifact", "watch", "remove", "--", id, watchID])
  }

  public func channelRail(executable: URL) async throws -> [ChannelRailRow] {
    let output = try await run(executable: executable, arguments: ["channel", "rail", "--json"])
    return ChannelRailRow.decodeRail(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func channelShow(executable: URL, channelID: String) async throws -> ChannelDetail {
    let output = try await run(
      executable: executable, arguments: ["channel", "show", "--json", "--", channelID])
    return try ChannelDetail.decode(AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func channelThreads(executable: URL, channelID: String, includeClosed: Bool) async throws
    -> [ChannelThread]
  {
    var arguments = ["channel", "thread", "list"]
    if includeClosed { arguments.append("--closed") }
    arguments += ["--json", "--", channelID]
    let output = try await run(executable: executable, arguments: arguments)
    return ChannelThread.decodeList(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func channelMembers(executable: URL, channelID: String) async throws -> [ChannelMember] {
    let output = try await run(
      executable: executable, arguments: ["channel", "member", "list", "--json", "--", channelID])
    return ChannelMember.decodeList(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func createChannelThread(executable: URL, channelID: String, title: String) async throws
    -> ChannelThread
  {
    let output = try await run(
      executable: executable,
      arguments: ["channel", "thread", "create", "--json", "--", channelID, title])
    guard let thread = ChannelThread.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
    else { throw AgnesCLIError.invalidJSON("channel thread create: missing id") }
    return thread
  }

  public func setChannelThreadClosed(executable: URL, threadID: String, closed: Bool) async throws
    -> ChannelThread
  {
    let output = try await run(
      executable: executable,
      arguments: ["channel", "thread", closed ? "close" : "reopen", "--json", "--", threadID])
    guard let thread = ChannelThread.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
    else { throw AgnesCLIError.invalidJSON("channel thread: missing id") }
    return thread
  }

  public func channelMessages(executable: URL, threadID: String, afterSeq: Int, limit: Int)
    async throws -> ChannelMessagePage
  {
    precondition(afterSeq >= 0 && limit > 0, "channelMessages needs afterSeq >= 0 and limit > 0")
    let output = try await run(
      executable: executable,
      arguments: [
        "channel", "messages", threadID, "--after-seq", String(afterSeq), "--limit", String(limit),
        "--json",
      ])
    return ChannelMessagePage.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func postChannelMessage(
    executable: URL, threadID: String, text: String, ask: Bool, viaFile: Bool
  ) async throws -> ChannelPostResult {
    var arguments = ["channel", "post"]
    let file = viaFile ? try PrivateTemporaryFile(contents: Data(text.utf8), suffix: ".txt") : nil
    defer { file?.remove() }
    if let file { arguments += ["--file", file.url.path] }
    arguments.append("--json")
    if ask { arguments.append("--ask") }
    arguments += ["--", threadID]
    if file == nil { arguments.append(text) }
    let output = try await run(executable: executable, arguments: arguments, acceptingFailure: true)
    guard output.exitCode == 0 else {
      if let refusal = ChannelPostRefusal.decode(output.standardOutput)
        ?? ChannelPostRefusal.decode(output.standardError)
      {
        throw refusal
      }
      throw Self.failure(
        exitCode: output.exitCode, standardError: output.standardError,
        standardOutput: output.standardOutput)
    }
    return ChannelPostResult.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func markChannelThreadRead(executable: URL, threadID: String, seq: Int) async throws
    -> ChannelReadResult
  {
    precondition(seq >= 0, "markChannelThreadRead(seq:) must not be negative, got \(seq)")
    let output = try await run(
      executable: executable,
      arguments: ["channel", "read", threadID, "--seq", String(seq), "--json"])
    return ChannelReadResult.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
  }

  public func channelTurn(executable: URL, turnID: String, stop: Bool) async throws -> ChannelTurn {
    var arguments = ["channel", "turn"]
    if stop { arguments.append("--stop") }
    arguments += ["--json", "--", turnID]
    let output = try await run(executable: executable, arguments: arguments)
    guard let turn = ChannelTurn.decode(try AgnesCLIOutputParser.parseValue(output.standardOutput))
    else { throw AgnesCLIError.invalidJSON("channel turn: missing id") }
    return turn
  }

  /// Cancelling the awaiting task cancels this exact child. The one-shot
  /// read commands have no caller-owned request id to `cancel(requestID:)`
  /// with, so task cancellation is their only handle — without it, quitting
  /// while a Chat discovery listing hangs left that child running. The
  /// runner keeps a cancel that lands before `Process.run()` and escalates
  /// SIGINT to SIGTERM to SIGKILL on a bounded timer either way.
  private func run(
    executable: URL, arguments unbound: [String], acceptingFailure: Bool = false,
    profile binding: CLIProfileBinding = .active
  ) async throws -> AgnesCLIProcessOutput {
    try Task.checkCancellation()
    let arguments: [String]
    switch binding {
    case .active: arguments = CLIProfileSelection.bound(unbound, to: profiles.current)
    case .unbound: arguments = unbound
    case .named(let name): arguments = CLIProfileSelection.bound(unbound, to: name)
    }
    let requestID = UUID()
    let runner = self.runner
    let token = log.begin(arguments: arguments)
    let output: AgnesCLIProcessOutput
    do {
      output = try await withTaskCancellationHandler {
        try await runner.run(
          requestID: requestID,
          executable: executable,
          arguments: arguments,
          environment: [
            "NO_COLOR": "1",
            "AGNES_NO_UPDATE_CHECK": "1",
          ]
        )
      } onCancel: {
        runner.cancel(requestID: requestID)
      }
    } catch {
      let cancelled = Task.isCancelled || error is CancellationError
      log.finish(
        token, outcome: cancelled ? .cancelled : .failed, exitStatus: nil,
        standardError: error.localizedDescription)
      if cancelled { throw CancellationError() }
      throw error
    }
    if Task.isCancelled {
      log.finish(
        token, outcome: .cancelled, exitStatus: output.exitCode,
        standardOutputBytes: output.standardOutput.utf8.count,
        standardError: output.standardError)
      throw CancellationError()
    }
    log.finish(
      token, outcome: output.exitCode == 0 ? .ok : .failed, exitStatus: output.exitCode,
      standardOutput: output.standardOutput, standardError: output.standardError)
    if output.standardOutputTruncated {
      throw AgnesCLIError.outputLimitExceeded(
        stream: "standard output",
        limitBytes: SystemAgnesCLIProcessRunner.defaultStandardOutputLimit
      )
    }
    if output.standardErrorTruncated {
      throw AgnesCLIError.outputLimitExceeded(
        stream: "standard error",
        limitBytes: SystemAgnesCLIProcessRunner.defaultStandardErrorLimit
      )
    }
    guard output.exitCode == 0 || acceptingFailure else {
      throw Self.failure(
        exitCode: output.exitCode, standardError: output.standardError,
        standardOutput: output.standardOutput)
    }
    return output
  }

  /// Click's "No such command" / "no such option" exits are how an older CLI
  /// reports a command this desktop build needs.
  private static let unknownCommandMarkers = ["No such command", "no such option", "No such option"]

  static func failure(exitCode: Int32, standardError: String, standardOutput: String)
    -> AgnesCLIError
  {
    for stream in [standardError, standardOutput] {
      let trimmed = stream.trimmingCharacters(in: .whitespacesAndNewlines)
      guard trimmed.hasPrefix("{"),
        let value = try? JSONDecoder().decode(JSONValue.self, from: Data(trimmed.utf8)),
        let code = value["error"]?.stringValue
      else { continue }
      return .typed(code: code, message: value["message"]?.stringValue ?? code)
    }
    if unknownCommandMarkers.contains(where: { standardError.contains($0) }) {
      return .typed(
        code: AgnesCLIError.commandUnavailableCode,
        message: standardError.trimmingCharacters(in: .whitespacesAndNewlines))
    }
    return .commandFailed(exitCode: exitCode, standardError: standardError)
  }
}

struct AgnesCLIProcessOutput: Sendable {
  let exitCode: Int32
  let standardOutput: String
  let standardError: String
  let standardOutputTruncated: Bool
  let standardErrorTruncated: Bool

  init(
    exitCode: Int32,
    standardOutput: String,
    standardError: String,
    standardOutputTruncated: Bool = false,
    standardErrorTruncated: Bool = false
  ) {
    self.exitCode = exitCode
    self.standardOutput = standardOutput
    self.standardError = standardError
    self.standardOutputTruncated = standardOutputTruncated
    self.standardErrorTruncated = standardErrorTruncated
  }
}

protocol AgnesCLIProcessRunning: Sendable {
  func run(
    requestID: UUID,
    executable: URL,
    arguments: [String],
    environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput
  func cancel(requestID: UUID)
  func cancelAll()
}

enum AgnesCLIOutputParser {
  /// One decoder configuration for every step-1 command: snake_case keys map
  /// to lowerCamelCase properties, unknown keys are ignored by `Decodable`.
  static let jsonDecoder: JSONDecoder = {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    return decoder
  }()

  static func decode<T: Decodable>(_ type: T.Type, from text: String) throws -> T {
    do {
      return try jsonDecoder.decode(type, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
  }

  static func parseLibraryList(_ text: String) throws -> LibraryModel {
    try decode(LibraryModel.self, from: text)
  }

  static func parseLibraryDetail(_ text: String) throws -> LibraryDetail {
    try decode(LibraryDetail.self, from: text)
  }

  /// `library add|remove --json` prints `{"row": {...}}`
  /// (`cli/commands/library.py:196-201`, `_membership`, verified read-only
  /// on `pd-desktop-web-ia-parity`) — this also accepts a bare row so an
  /// existing hand-authored test fixture that predates that finding keeps
  /// decoding.
  static func parseLibraryRow(_ text: String) throws -> LibraryRow {
    if let wrapped = try? decode(LibraryRowEnvelope.self, from: text) {
      return wrapped.row
    }
    return try decode(LibraryRow.self, from: text)
  }

  static func parseWhoami(_ text: String) throws -> AccountIdentity {
    try decode(AccountIdentity.self, from: text)
  }

  static func parseStatus(_ text: String) throws -> CLIStatusReport {
    try decode(CLIStatusReport.self, from: text)
  }

  static func parseAuthStatus(_ text: String) throws -> AuthStatus {
    try decode(AuthStatus.self, from: text)
  }

  static func parseAuthLogout(_ text: String) throws -> AuthLogoutResult {
    try decode(AuthLogoutResult.self, from: text)
  }

  static func parseAgentCards(_ text: String) throws -> [AgentCard] {
    try decode(AgentCardEnvelope.self, from: text).data
  }

  static func parseChatSuggestions(_ text: String) throws -> [ChatSuggestion] {
    try decode(ChatSuggestionEnvelope.self, from: text).items
  }

  static func parseSearch(_ text: String) throws -> SearchResponse {
    try decode(SearchResponse.self, from: text)
  }

  static func parseConversationFiles(_ text: String) throws -> [ConversationFile] {
    try decode(ConversationFileEnvelope.self, from: text).files
  }

  /// Same decode, also surfacing `truncated`.
  static func parseConversationFilesPage(_ text: String) throws -> ConversationFilesPage {
    let envelope = try decode(ConversationFileEnvelope.self, from: text)
    return ConversationFilesPage(files: envelope.files, truncated: envelope.truncated)
  }

  static func parseTranscriptMessages(_ text: String) throws -> [ChatTranscriptMessage] {
    try decode(ChatTranscriptEnvelope.self, from: text).messages
  }

  /// `agnes chat sessions pin|rename|… --json` returns the updated row.
  static func parseConversationRow(_ text: String) throws -> ConversationRow {
    let value: JSONValue
    do {
      value = try JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
    guard let id = value["id"]?.stringValue else {
      throw AgnesCLIError.invalidJSON("conversation row has no id")
    }
    return ConversationRow(
      id: id,
      title: value["title"]?.stringValue,
      agentID: value["agent_id"]?.stringValue,
      surface: value["surface"]?.stringValue,
      lastMessageAt: value["last_message_at"]?.stringValue,
      messageCount: value["message_count"]?.intValue,
      pinned: value["pinned"]?.boolValue,
      archived: value["archived"]?.boolValue
    )
  }

  static func parseValue(_ text: String) throws -> JSONValue {
    do {
      return try JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
  }

  static func parseAgentConversations(_ text: String) throws -> [AgentConversationRow] {
    let value = try parseValue(text)
    guard let rows = value["data"]?.arrayValue ?? value.arrayValue else {
      throw AgnesCLIError.invalidJSON("expected {data: [...]} of agent conversations")
    }
    return AgentConversationRow.ordered(rows.compactMap(AgentConversationRow.decode))
  }

  static func parseAgentThreads(_ text: String) throws -> AgentThreadPage {
    let value = try parseValue(text)
    guard let rows = value["data"]?.arrayValue else {
      throw AgnesCLIError.invalidJSON("expected {data: [...]} of topics")
    }
    let hasMore = value["has_more"]?.boolValue ?? false
    return AgentThreadPage(
      rows: rows.compactMap(AgentThreadRow.decode),
      nextCursor: hasMore ? value["next_cursor"]?.stringValue : nil)
  }

  static func parseAgentThread(_ text: String) throws -> AgentThreadRow {
    guard let row = AgentThreadRow.decode(try parseValue(text)) else {
      throw AgnesCLIError.invalidJSON("topic has no session_id")
    }
    return row
  }

  static func parseNotifications(_ text: String) throws -> NotificationPage {
    let value = try parseValue(text)
    guard let items = value["items"]?.arrayValue else {
      throw AgnesCLIError.invalidJSON("expected {items: [...]} of notifications")
    }
    return NotificationPage(
      items: items.compactMap(NotificationItem.decode),
      nextCursor: value["next_cursor"].flatMap { $0.isNull ? nil : $0.stringValue })
  }

  static func parseInstructionChange(_ text: String) throws -> StandingInstructionChange {
    let value = try parseValue(text)
    guard let id = value["instruction_id"]?.stringValue ?? value["id"]?.stringValue,
      let revision = value["revision_id"]?.stringValue
    else {
      throw AgnesCLIError.invalidJSON("instruction change has no id or revision_id")
    }
    return StandingInstructionChange(instructionID: id, revisionID: revision)
  }

  static func parseAgentUsage(_ text: String) throws -> AgentUsage {
    do {
      return try JSONDecoder().decode(AgentUsage.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
  }

  static func parseAgentRun(_ text: String) throws -> AgentRunResult {
    let events: [[String: Any]]
    let parsedObject: Any
    do {
      parsedObject = try JSONSerialization.jsonObject(with: Data(text.utf8))
      guard let parsed = parsedObject as? [[String: Any]] else {
        throw AgnesCLIError.invalidJSON("expected an array of AG-UI events")
      }
      events = parsed
    } catch let error as AgnesCLIError {
      throw error
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }

    var deltas = ""
    var finalContent: String?
    var runError: String?
    var finished = false
    var inspectedEvents: [AgentRunEvent] = []

    for (offset, event) in events.enumerated() {
      let type = (event["type"] as? String) ?? "UNKNOWN"
      switch type {
      case "TEXT_MESSAGE_CONTENT":
        if let delta = event["delta"] as? String {
          deltas += delta
        }
      case "TEXT_MESSAGE_END":
        if let content = event["content"] as? String, !content.isEmpty {
          finalContent = content
        }
      case "RUN_ERROR":
        runError = (event["message"] as? String) ?? "run error"
      case "RUN_FINISHED":
        finished = true
      default:
        break
      }
      inspectedEvents.append(inspectedEvent(sequence: offset + 1, type: type, event: event))
    }

    let rawAnswer =
      deltas.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      ? (finalContent ?? deltas)
      : deltas
    let answer = NextActionsTrailer.parse(rawAnswer).text

    let outcome: AgentRunOutcome
    let errorMessage: String?
    if let runError {
      outcome = .failed
      errorMessage = runError
    } else if finished {
      outcome = .completed
      errorMessage = nil
    } else {
      outcome = .truncated
      errorMessage = "The event stream ended without RUN_FINISHED or RUN_ERROR."
    }

    return AgentRunResult(
      outcome: outcome,
      answer: answer,
      events: inspectedEvents,
      rawEventsJSON: prettyJSON(parsedObject),
      errorMessage: errorMessage
    )
  }

  private static func inspectedEvent(
    sequence: Int,
    type: String,
    event: [String: Any]
  ) -> AgentRunEvent {
    let title: String
    let detail: String?

    switch type {
    case "RUN_STARTED":
      title = "Run started"
      detail = nil
    case "TEXT_MESSAGE_CONTENT":
      title = "Answer streamed"
      detail = compact(event["delta"])
    case "TEXT_MESSAGE_END":
      title = "Answer completed"
      if let content = event["content"] as? String {
        detail = "\(content.count) characters"
      } else {
        detail = nil
      }
    case "TOOL_CALL_START":
      title = "Tool call"
      detail = compact(event["name"]) ?? "tool"
    case "TOOL_CALL_END":
      title = "Tool result"
      detail = compact(event["result"])
    case "RUN_FINISHED":
      title = "Run finished"
      detail = nil
    case "RUN_ERROR":
      title = "Run error"
      detail = compact(event["message"]) ?? "Unknown run error"
    default:
      title = type.replacingOccurrences(of: "_", with: " ").capitalized
      detail = nil
    }

    return AgentRunEvent(
      sequence: sequence,
      type: type,
      title: title,
      detail: detail,
      rawJSON: prettyJSON(event)
    )
  }

  private static func compact(_ value: Any?) -> String? {
    guard let value else { return nil }
    let raw: String
    if let string = value as? String {
      raw = string
    } else {
      raw = prettyJSON(value).replacingOccurrences(of: "\n", with: " ")
    }
    let collapsed = raw.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    guard !collapsed.isEmpty else { return nil }
    return collapsed.count > 220 ? String(collapsed.prefix(217)) + "…" : collapsed
  }

  /// `agnes chat sessions --json` prints either the legacy bare array of
  /// server rows, or (spec 5.3) the paged `{"sessions": [...], "next_cursor":
  /// ...}` shape once `--limit`/`--cursor` is in play. `next_cursor` is not
  /// yet surfaced to the caller — this method's return type stays
  /// `[ConversationRow]` until a later task wires paging through to a caller
  /// that needs it — but either wire shape parses without throwing.
  static func parseChatSessions(_ text: String) throws -> [ConversationRow] {
    try parseChatSessionsPage(text).rows
  }

  /// Same wire tolerance as `parseChatSessions` (a bare array, or the
  /// paged `{"sessions": [...], "next_cursor": ...}` shape), but also
  /// surfaces `next_cursor` — `nil` for the bare-array shape, since that
  /// CLI has nothing more to page through.
  static func parseChatSessionsPage(_ text: String) throws -> ConversationPage {
    let value: JSONValue
    do {
      value = try JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
    let rows: [JSONValue]
    let nextCursor: String?
    if let array = value.arrayValue {
      rows = array
      nextCursor = nil
    } else if let paged = value["sessions"]?.arrayValue {
      rows = paged
      nextCursor = value["next_cursor"]?.stringValue
    } else {
      throw AgnesCLIError.invalidJSON(
        "expected an array of conversation rows or a paged {sessions, next_cursor} object")
    }
    let parsed = rows.compactMap { row -> ConversationRow? in
      guard let id = row["id"]?.stringValue else { return nil }
      return ConversationRow(
        id: id,
        title: row["title"]?.stringValue,
        agentID: row["agent_id"]?.stringValue,
        surface: row["surface"]?.stringValue,
        lastMessageAt: row["last_message_at"]?.stringValue,
        messageCount: row["message_count"]?.intValue,
        pinned: row["pinned"]?.boolValue,
        archived: row["archived"]?.boolValue
      )
    }
    return ConversationPage(rows: parsed, nextCursor: nextCursor)
  }

  /// `agnes agent list --json` prints the `data` array of `GET /api/v1/agents`.
  /// `parseAgentCards` (below via `AgentCardEnvelope`) tolerates both the real
  /// bare array and a `{"data": [...]}` envelope; this used to hard-require the
  /// bare array for the exact same command (`agent list --json`) — one CLI
  /// response, two different tolerances depending which caller reads it. Now
  /// shares the same tolerance.
  static func parseAgents(_ text: String) throws -> [AgentRow] {
    let value: JSONValue
    do {
      value = try JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
    guard let rows = value.arrayValue ?? value["data"]?.arrayValue else {
      throw AgnesCLIError.invalidJSON("expected an array of agents")
    }
    return rows.compactMap { row in
      guard let id = row["id"]?.stringValue, let slug = row["slug"]?.stringValue else { return nil }
      return AgentRow(id: id, slug: slug, name: row["name"]?.stringValue ?? slug)
    }
  }

  private static func prettyJSON(_ value: Any) -> String {
    guard JSONSerialization.isValidJSONObject(value),
      let data = try? JSONSerialization.data(
        withJSONObject: value,
        options: [.prettyPrinted, .sortedKeys]
      )
    else {
      return String(describing: value)
    }
    return String(decoding: data, as: UTF8.self)
  }
}
