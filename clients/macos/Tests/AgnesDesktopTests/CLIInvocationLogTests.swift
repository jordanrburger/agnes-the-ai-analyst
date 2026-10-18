import Foundation
import XCTest

@testable import AgnesDesktop

final class CLIInvocationLogTests: XCTestCase {
  func testArgvKeepsTheCommandAndIdsButRedactsUserContent() {
    let prompt = CLIRedaction.redact(
      arguments: ["chat", "--agent", "sales", "--once", "my secret prompt", "--json"])
    XCTAssertEqual(
      prompt.arguments,
      ["chat", "--agent", "sales", "--once", "<redacted:16 chars>", "--json"])

    let search = CLIRedaction.redact(
      arguments: ["search", "--limit", "20", "--json", "--", "quarterly revenue"])
    XCTAssertEqual(
      search.arguments, ["search", "--limit", "20", "--json", "--", "<redacted:17 chars>"])

    let upload = CLIRedaction.redact(
      arguments: ["library", "upload", "/Users/alice/q3.csv", "--json"])
    XCTAssertEqual(upload.arguments, ["library", "upload", "<redacted:19 chars>", "--json"])

    let show = CLIRedaction.redact(arguments: ["library", "show", "skill", "s_1", "--json"])
    XCTAssertEqual(show.arguments, ["library", "show", "skill", "s_1", "--json"])
    XCTAssertEqual(CLIRedaction.operation(for: show.arguments), "library show")
  }

  func testStandardErrorIsRedactedAndCappedBeforeItIsKept() throws {
    let log = CLIInvocationLog()
    let token = log.begin(arguments: ["chat", "--agent", "sales", "--once", "leak me", "--json"])
    let jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1In0.c2lnbmF0dXJl"
    let noise = String(repeating: "x", count: CLIInvocationLog.standardErrorTailBytes)
    log.finish(
      token, outcome: .failed, exitStatus: 1,
      standardError: noise + " prompt was leak me, token \(jwt), Bearer abcdefghijk")

    let entry = try XCTUnwrap(log.snapshot().first)
    XCTAssertEqual(entry.operation, "chat")
    XCTAssertFalse(entry.arguments.joined().contains("leak me"))
    XCTAssertFalse(entry.standardErrorTail.contains("leak me"))
    XCTAssertFalse(entry.standardErrorTail.contains(jwt))
    XCTAssertFalse(entry.standardErrorTail.contains("abcdefghijk"))
    XCTAssertLessThanOrEqual(
      entry.standardErrorTail.utf8.count, CLIInvocationLog.standardErrorTailBytes)
  }

  func testTheRingBufferKeepsTheNewestEntries() {
    let log = CLIInvocationLog()
    for index in 0..<(CLIInvocationLog.maxEntries + 5) {
      let token = log.begin(arguments: ["library", "show", "skill", "s_\(index)", "--json"])
      log.finish(token, outcome: .ok, exitStatus: 0)
    }
    let entries = log.snapshot()
    XCTAssertEqual(entries.count, CLIInvocationLog.maxEntries)
    XCTAssertEqual(entries.last?.arguments[3], "s_\(CLIInvocationLog.maxEntries + 4)")
  }

  func testCapturedResponsesDropFileNamesAndPaths() throws {
    let log = CLIInvocationLog()
    log.setCapturingResponses(true)
    let token = log.begin(arguments: ["chat", "sessions", "files", "chat_1", "--json"])
    log.finish(
      token, outcome: .ok, exitStatus: 0,
      standardOutput: #"{"data": [{"id": "f_1", "path": "workspace/orders.csv", "name": "orders.csv", "size": 12}], "results": [{"filename": "q3-payroll.xlsx"}]}"#)

    let captured = try XCTUnwrap(log.snapshot().first?.capturedResponse)

    for leaked in ["orders.csv", "workspace/orders", "q3-payroll"] {
      XCTAssertFalse(captured.contains(leaked), "captured response leaked \(leaked)")
    }
    XCTAssertTrue(captured.contains("f_1"))
  }

  func testDiagnosticsCarryOnlyAllowlistedFields() throws {
    let log = CLIInvocationLog()
    log.setCapturingResponses(true)
    let secretPath = "/Users/alice/Payroll 2026.xlsx"
    let read = log.begin(arguments: ["library", "list", "--query", "payroll bonus", "--json"])
    log.finish(
      read, outcome: .ok, exitStatus: 0,
      standardOutput: #"{"tabs": [{"label": "payroll bonus", "content": "salary table"}]}"#)
    let failed = log.begin(arguments: ["library", "upload", secretPath, "--json"])
    log.finish(
      failed, outcome: .failed, exitStatus: 1,
      standardError: #"{"error": "busy", "message": "cookie=sessionid42 \#(secretPath)"}"#)
    let identity = try AgnesCLIOutputParser.parseWhoami(CLIFixture.text("handauthored_whoami"))

    let report = ExpertDiagnostics.report(
      ExpertDiagnosticsInput(
        generatedAt: Date(), appVersion: "1.0", cliVersion: "agnes 9.9",
        accountID: identity.accountId, instanceID: identity.instance.id, email: identity.email,
        credential: identity.credential, features: identity.features, entries: log.snapshot()))

    for leaked in [
      "payroll", "salary", "Payroll", "alice", "sessionid42", identity.email, identity.accountId,
    ] {
      XCTAssertFalse(report.contains(leaked), "diagnostics leaked \(leaked)")
    }
    XCTAssertTrue(report.contains("library upload failed error=busy exit=1"))
    XCTAssertTrue(report.contains("can_agent_profiles: on"))
    XCTAssertTrue(report.contains("can_notifications: unknown"))
  }
}
