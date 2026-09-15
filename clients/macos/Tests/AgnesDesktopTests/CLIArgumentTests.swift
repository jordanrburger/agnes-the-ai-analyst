import Foundation
import XCTest

@testable import AgnesDesktop

/// Records every invocation so the adapter's argument arrays are asserted
/// exactly — a wrong flag order or a missing `--json` is a silent failure at
/// runtime otherwise.
final class RecordingProcessRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var _invocations: [[String]] = []
  private var _stdout = "{}"
  private var _exitCode: Int32 = 0
  private var _stderr = ""

  var invocations: [[String]] { lock.withLock { _invocations } }
  var stdout: String {
    get { lock.withLock { _stdout } }
    set { lock.withLock { _stdout = newValue } }
  }
  var exitCode: Int32 {
    get { lock.withLock { _exitCode } }
    set { lock.withLock { _exitCode = newValue } }
  }
  var stderr: String {
    get { lock.withLock { _stderr } }
    set { lock.withLock { _stderr = newValue } }
  }

  func run(
    requestID: UUID, executable: URL, arguments: [String], environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    lock.withLock { _invocations.append(arguments) }
    return AgnesCLIProcessOutput(
      exitCode: exitCode, standardOutput: stdout, standardError: stderr)
  }

  func cancel(requestID: UUID) {}
  func cancelAll() {}
}

final class CLIArgumentTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  func testLibraryListBuildsEveryFlag() async throws {
    let runner = RecordingProcessRunner()
    runner.stdout = try CLIFixture.text("handauthored_library_list")
    let client = AgnesCLIClient(runner: runner)

    _ = try await client.libraryList(
      executable: executable,
      query: LibraryQuery(
        tab: "knowledge", section: "data_package", query: "crm",
        filters: [.kind("data_package"), .notAdded], sort: .nameAsc, inStack: true,
        limit: 50, cursor: "c1"))

    XCTAssertEqual(
      try XCTUnwrap(runner.invocations.first),
      [
        "library", "list", "--tab", "knowledge", "--section", "data_package",
        "--query", "crm", "--filter", "kind=data_package,not_added",
        "--sort", "name_asc", "--in-stack", "--limit", "50", "--cursor", "c1", "--json",
      ])
  }

  func testConversationCommandsBuildTheirArguments() async throws {
    let runner = RecordingProcessRunner()
    runner.stdout = #"{"id":"s1","title":"Renamed","pinned":true,"archived":false}"#
    let client = AgnesCLIClient(runner: runner)

    _ = try await client.pinConversation(executable: executable, conversationID: "s1", pinned: true)
    _ = try await client.renameConversation(
      executable: executable, conversationID: "s1", title: "Renamed")
    _ = try await client.setConversationArchived(
      executable: executable, conversationID: "s1", archived: true)
    try await client.deleteConversation(
      executable: executable, conversationID: "s1", permanent: true)

    XCTAssertEqual(
      runner.invocations,
      [
        ["chat", "sessions", "pin", "s1", "--json"],
        ["chat", "sessions", "rename", "s1", "Renamed", "--json"],
        ["chat", "sessions", "archive", "s1", "--json"],
        ["chat", "sessions", "delete", "s1", "--permanent", "--json"],
      ])
  }

  /// Spec 5.8: `not_signed_in` and `credential_expired` are shared typed
  /// errors every command can answer, and the desktop maps both to one state.
  func testTypedAuthErrorIsSurfacedAsSuch() async throws {
    let runner = RecordingProcessRunner()
    runner.exitCode = 1
    runner.stdout = ""
    runner.stderr = #"{"error":"credential_expired","message":"Your Agnes credential expired."}"#
    let client = AgnesCLIClient(runner: runner)

    do {
      _ = try await client.whoami(executable: executable)
      XCTFail("expected a typed error")
    } catch let error as AgnesCLIError {
      XCTAssertEqual(error, .typed(code: "credential_expired", message: "Your Agnes credential expired."))
      XCTAssertTrue(error.isAuthenticationFailure)
    }
  }

  func testUnknownSubcommandBecomesCommandUnavailable() async throws {
    let runner = RecordingProcessRunner()
    runner.exitCode = 2
    runner.stderr = "Usage: agnes chat [OPTIONS] COMMAND [ARGS]...\nError: No such command 'suggestions'."
    let client = AgnesCLIClient(runner: runner)

    do {
      _ = try await client.chatSuggestions(executable: executable)
      XCTFail("expected a typed error")
    } catch let error as AgnesCLIError {
      XCTAssertTrue(error.isCommandUnavailable)
    }
  }
}
