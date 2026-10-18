import Foundation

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
  func authLogin(executable: URL) async throws {}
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
}
