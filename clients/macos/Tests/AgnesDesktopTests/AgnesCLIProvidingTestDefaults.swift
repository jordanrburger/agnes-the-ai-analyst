import Foundation

@testable import AgnesCore
@testable import AgnesDesktop

/// Shared "not used" defaults for the step-1 surfaces (`whoami` through
/// `search`) that neither `ChatTestCLI` (`FakeChatSessionRunner.swift`) nor
/// `ModelTestCLI` (`AppModelTests.swift`) exercises.
///
/// Before this, both doubles carried the same 21 near-identical bodies by
/// hand — every future protocol method had to be added twice, with the
/// build breaking as the only reminder. A protocol extension default is
/// used by any conforming type that does not provide its own
/// implementation, so a double now needs to override only what its own
/// tests actually drive (neither does, today). `AgnesCLIClient` itself is
/// unaffected: it implements every one of these directly, and a type's own
/// method always wins over a protocol extension default.
extension AgnesCLIProviding {
  func chatHelpText(executable: URL) async throws -> String { "" }
  func whoami(executable: URL) async throws -> AccountIdentity {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func status(executable: URL) async throws -> CLIStatusReport {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func authStatus(executable: URL) async throws -> AuthStatus {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func authLogin(executable: URL, target: SignInTarget?) async throws {}
  func profileList(executable: URL) async throws -> CLIProfileList {
    throw AgnesCLIError.typed(code: AgnesCLIError.commandUnavailableCode, message: "not used")
  }
  func authLogout(executable: URL) async throws -> AuthLogoutResult {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func libraryList(executable: URL, query: LibraryQuery) async throws -> LibraryModel {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func libraryShow(executable: URL, kind: String, id: String) async throws -> LibraryDetail {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func libraryAdd(executable: URL, kind: String, id: String) async throws -> LibraryRow {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func libraryRemove(executable: URL, kind: String, id: String) async throws -> LibraryRow {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func libraryUpload(executable: URL, file: URL) async throws -> LibraryRow {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func chatSuggestions(executable: URL) async throws -> [ChatSuggestion] { [] }
  func conversationFiles(executable: URL, conversationID: String) async throws
    -> [ConversationFile]
  { [] }
  func conversationFilesPage(executable: URL, conversationID: String) async throws
    -> ConversationFilesPage
  { ConversationFilesPage(files: [], truncated: false) }
  func downloadConversationFile(
    executable: URL, conversationID: String, fileID: String, to destination: URL
  ) async throws {}
  func chatTranscriptMarkdown(executable: URL, conversationID: String) async throws -> String {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func chatTranscriptMessages(executable: URL, conversationID: String) async throws
    -> [ChatTranscriptMessage]
  { [] }
  func pinConversation(executable: URL, conversationID: String, pinned: Bool) async throws
    -> ConversationRow
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func renameConversation(executable: URL, conversationID: String, title: String) async throws
    -> ConversationRow
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func setConversationArchived(executable: URL, conversationID: String, archived: Bool) async throws
    -> ConversationRow
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func deleteConversation(executable: URL, conversationID: String, permanent: Bool) async throws {}
  func agentCards(executable: URL) async throws -> [AgentCard] { [] }
  func search(executable: URL, term: String, limit: Int) async throws -> SearchResponse {
    SearchResponse()
  }
  func commandAvailable(executable: URL, path: [String]) async throws -> Bool { true }
  func agentConversations(executable: URL) async throws -> [AgentConversationRow] { [] }
  func agentThreads(executable: URL, agentSlug: String, closed: Bool, cursor: String?) async throws
    -> AgentThreadPage
  { AgentThreadPage(rows: [], nextCursor: nil) }
  func createTopic(executable: URL, agentSlug: String, title: String) async throws -> AgentThreadRow {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func renameTopic(executable: URL, topicID: String, title: String) async throws {}
  func setTopicClosed(executable: URL, topicID: String, closed: Bool) async throws {}
  func markThreadRead(executable: URL, target: AgentThreadTarget, seq: Int) async throws {}
  func notifications(executable: URL, section: InboxSection, before: String?, limit: Int)
    async throws -> NotificationPage
  { NotificationPage(items: [], nextCursor: nil) }
  func notificationCounts(executable: URL) async throws -> NotificationCounts {
    NotificationCounts()
  }
  func markNotificationRead(executable: URL, id: String) async throws {}
  func markNotificationUnread(executable: URL, id: String) async throws {}
  func markAllNotificationsRead(executable: URL, section: InboxSection) async throws {}
  func markNotificationsSeen(executable: URL) async throws {}
  func standingInstructions(executable: URL, agentSlug: String) async throws
    -> StandingInstructionList
  { StandingInstructionList(items: []) }
  func addStandingInstruction(executable: URL, agentSlug: String, text: String) async throws
    -> StandingInstructionChange
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func editStandingInstruction(
    executable: URL, agentSlug: String, instructionID: String, text: String
  ) async throws -> StandingInstructionChange {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func removeStandingInstruction(executable: URL, agentSlug: String, instructionID: String)
    async throws -> StandingInstructionChange
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func undoStandingInstruction(executable: URL, agentSlug: String, revisionID: String) async throws {}
  func commandHelpText(executable: URL, path: [String]) async throws -> String { "" }
  func artifactList(executable: URL, query: ArtifactQuery) async throws -> ArtifactPage {
    ArtifactPage(rows: [], total: 0, offset: query.offset)
  }
  func artifactShow(executable: URL, id: String) async throws -> ArtifactDetail {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func artifactVersions(executable: URL, id: String) async throws -> [ArtifactVersionRow] { [] }
  func artifactComments(executable: URL, id: String) async throws -> ArtifactComments {
    ArtifactComments(threads: [], mayComment: false)
  }
  func postArtifactComment(executable: URL, id: String, body: String, thread: String?)
    async throws
  {}
  func artifactText(executable: URL, id: String) async throws -> ArtifactText {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func artifactDefaultWatchChannel(executable: URL) async throws -> String? { nil }
  func watchArtifact(executable: URL, id: String, channelID: String) async throws {}
  func artifactWatchIDs(executable: URL, id: String) async throws -> [String] { [] }
  func unwatchArtifact(executable: URL, id: String, watchID: String) async throws {}
  func channelRail(executable: URL) async throws -> [ChannelRailRow] { [] }
  func channelMembers(executable: URL, channelID: String) async throws -> [ChannelMember] { [] }
  func channelShow(executable: URL, channelID: String) async throws -> ChannelDetail {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func channelThreads(executable: URL, channelID: String, includeClosed: Bool) async throws
    -> [ChannelThread]
  { [] }
  func createChannelThread(executable: URL, channelID: String, title: String) async throws
    -> ChannelThread
  { throw AgnesCLIError.invalidJSON("not used") }
  func setChannelThreadClosed(executable: URL, threadID: String, closed: Bool) async throws
    -> ChannelThread
  { throw AgnesCLIError.invalidJSON("not used") }
  func channelMessages(executable: URL, threadID: String, afterSeq: Int, limit: Int) async throws
    -> ChannelMessagePage
  { ChannelMessagePage(messages: []) }
  func postChannelMessage(
    executable: URL, threadID: String, text: String, ask: Bool, viaFile: Bool
  ) async throws
    -> ChannelPostResult
  { throw AgnesCLIError.invalidJSON("not used") }
  func markChannelThreadRead(executable: URL, threadID: String, seq: Int) async throws
    -> ChannelReadResult
  { ChannelReadResult(readSeq: seq, unread: 0) }
  func channelTurn(executable: URL, turnID: String, stop: Bool) async throws -> ChannelTurn {
    throw AgnesCLIError.invalidJSON("not used")
  }
}
