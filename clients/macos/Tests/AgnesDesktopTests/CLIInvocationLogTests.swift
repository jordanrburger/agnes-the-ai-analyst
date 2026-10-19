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

    let rename = CLIRedaction.redact(
      arguments: ["chat", "sessions", "rename", "s_1", "Budget", "--json"])
    XCTAssertEqual(
      rename.arguments, ["chat", "sessions", "rename", "s_1", "<redacted:6 chars>", "--json"])

    let instruction = CLIRedaction.redact(
      arguments: ["agent", "instructions", "edit", "sales", "2", "Concise", "--json"])
    XCTAssertEqual(
      instruction.arguments,
      ["agent", "instructions", "edit", "sales", "2", "<redacted:7 chars>", "--json"])

    let show = CLIRedaction.redact(arguments: ["library", "show", "skill", "s_1", "--json"])
    XCTAssertEqual(show.arguments, ["library", "show", "skill", "s_1", "--json"])
    XCTAssertEqual(CLIRedaction.operation(for: show.arguments), "library show")

    let topic = CLIRedaction.redact(
      arguments: ["chat", "topic", "new", "--json", "--", "sales", "Layoffs"])
    XCTAssertEqual(
      topic.arguments, ["chat", "topic", "new", "--json", "--", "sales", "<redacted:7 chars>"])

    let dashTitle = CLIRedaction.redact(
      arguments: ["chat", "topic", "rename", "--json", "--", "t_1", "-draft"])
    XCTAssertEqual(
      dashTitle.arguments, ["chat", "topic", "rename", "--json", "--", "t_1", "<redacted:6 chars>"])

    let terminated = CLIRedaction.redact(
      arguments: ["agent", "instructions", "edit", "--json", "--", "sales", "i_1", "Brief"])
    XCTAssertEqual(
      terminated.arguments,
      ["agent", "instructions", "edit", "--json", "--", "sales", "i_1", "<redacted:5 chars>"])

    let comment = CLIRedaction.redact(
      arguments: ["artifact", "comment", "--body=Looks wrong", "--thread", "t_1", "--json", "--", "a_1"])
    XCTAssertFalse(comment.arguments.contains { $0.contains("Looks wrong") })
    XCTAssertEqual(comment.arguments[2], "--body=<redacted:11 chars>")
    XCTAssertEqual(CLIRedaction.operation(for: comment.arguments), "artifact comment")

    let artifactSearch = CLIRedaction.redact(
      arguments: ["artifact", "list", "--view", "all", "--envelope", "--json", "--", "board pack"])
    XCTAssertEqual(artifactSearch.arguments.last, "<redacted:10 chars>")

    let post = CLIRedaction.redact(
      arguments: ["channel", "post", "--json", "--ask", "--", "th_1", "Q3 board numbers"])
    XCTAssertEqual(
      post.arguments,
      ["channel", "post", "--json", "--ask", "--", "th_1", "<redacted:16 chars>"])
    XCTAssertFalse(CLIRedaction.isReadOperation("channel post", arguments: post.arguments))

    let teamTopic = CLIRedaction.redact(
      arguments: ["channel", "thread", "create", "--json", "--", "ch_1", "Layoffs"])
    XCTAssertEqual(
      teamTopic.arguments,
      ["channel", "thread", "create", "--json", "--", "ch_1", "<redacted:7 chars>"])

    let stop = ["channel", "turn", "--stop", "--json", "--", "turn_1"]
    XCTAssertEqual(CLIRedaction.redact(arguments: stop).arguments, stop)
    XCTAssertFalse(CLIRedaction.isReadOperation("channel turn", arguments: stop))
  }

  func testStandardErrorIsRedactedAndCappedBeforeItIsKept() throws {
    let log = CLIInvocationLog()
    let token = log.begin(arguments: ["chat", "--agent", "sales", "--once", "leak me", "--json"])
    let jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1In0.c2lnbmF0dXJl"
    let noise = String(repeating: "x", count: CLIInvocationLog.standardErrorTailBytes)
    let stderr =
      noise + " prompt was leak me, token \(jwt), Bearer abcdefghijk,"
      + " document \u{201C}Board minutes\u{201D} and \"Q3 plan\" not found"
    log.finish(token, outcome: .failed, exitStatus: 1, standardError: stderr)

    let entry = try XCTUnwrap(log.snapshot().first)
    XCTAssertEqual(entry.operation, "chat")
    XCTAssertEqual(entry.errorCategory, "process_error")
    XCTAssertFalse(entry.arguments.joined().contains("leak me"))
    for leaked in ["leak me", jwt, "abcdefghijk", "Board minutes", "Q3 plan"] {
      XCTAssertFalse(entry.standardErrorTail.contains(leaked), "stderr kept \(leaked)")
    }
    XCTAssertLessThanOrEqual(
      entry.standardErrorTail.utf8.count, CLIInvocationLog.standardErrorSummaryBytes)

    log.setCapturingResponses(true)
    let captured = log.begin(arguments: ["library", "list", "--json"])
    log.finish(captured, outcome: .failed, exitStatus: 1, standardError: stderr)
    let full = try XCTUnwrap(log.snapshot().last)
    XCTAssertGreaterThan(
      full.standardErrorTail.utf8.count, CLIInvocationLog.standardErrorSummaryBytes)
    XCTAssertLessThanOrEqual(
      full.standardErrorTail.utf8.count, CLIInvocationLog.standardErrorTailBytes)
    XCTAssertFalse(full.standardErrorTail.contains(jwt))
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
