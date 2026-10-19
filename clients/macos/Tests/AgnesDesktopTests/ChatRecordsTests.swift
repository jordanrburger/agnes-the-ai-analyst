import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class ChatRecordsTests: XCTestCase {

  // MARK: fixture integrity

  func testBundledGoldensAreByteIdenticalToTheRepoFixtures() throws {
    let repoDirectory = ChatFixture.repositoryRoot
      .appendingPathComponent("tests/fixtures/chat_jsonl")
    let repoNames = try FileManager.default
      .contentsOfDirectory(atPath: repoDirectory.path)
      .filter { $0.hasSuffix(".jsonl") }
      .map { String($0.dropLast(".jsonl".count)) }
      .sorted()

    XCTAssertEqual(
      repoNames, ChatFixture.repoGoldenNames.sorted(),
      "a golden was added or removed in tests/fixtures/chat_jsonl — copy it into "
        + "Tests/AgnesDesktopTests/Fixtures/ and update ChatFixture.repoGoldenNames"
    )
    for name in repoNames {
      let repo = try Data(contentsOf: repoDirectory.appendingPathComponent("\(name).jsonl"))
      XCTAssertEqual(try ChatFixture.data(name), repo, "bundled copy of \(name).jsonl drifted")
    }
  }

  func testEveryHandAuthoredFixtureCarriesTheHandAuthoredPrefix() throws {
    for name in ChatFixture.handAuthoredNames {
      XCTAssertTrue(name.hasPrefix("handauthored_"))
      _ = try ChatFixture.data(name)
    }
  }

  // MARK: JSONValue

  func testJSONValueRoundTripsAndExposesTypedAccessors() throws {
    let raw = Data(#"{"n":5,"f":1.5,"b":true,"s":"x","a":[1,null],"o":{"k":"v"}}"#.utf8)
    let value = try JSONDecoder().decode(JSONValue.self, from: raw)

    XCTAssertEqual(value["n"]?.intValue, 5)
    XCTAssertEqual(value["f"]?.intValue, nil)
    XCTAssertEqual(value["b"]?.boolValue, true)
    XCTAssertEqual(value["s"]?.stringValue, "x")
    XCTAssertEqual(value["a"]?.arrayValue?.count, 2)
    XCTAssertEqual(value["a"]?.arrayValue?[1].isNull, true)
    XCTAssertEqual(value["o"]?["k"]?.stringValue, "v")
    XCTAssertEqual(value["missing"], nil)

    let reencoded = try JSONEncoder().encode(value)
    XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: reencoded), value)
  }

  func testJSONValuePrettyPrintsIntegralNumbersWithoutADecimalPoint() throws {
    let value = try JSONDecoder().decode(JSONValue.self, from: Data(#"{"status":409}"#.utf8))
    XCTAssertTrue(value.prettyPrinted.contains("\"status\" : 409"), value.prettyPrinted)
  }

  // MARK: goldens

  func testSuccessGoldenDecodesToTheExpectedSequence() throws {
    let records = try ChatFixture.records("success")

    guard case .hello(let hello) = records[0] else { return XCTFail("record 0 is not HELLO") }
    XCTAssertEqual(hello.protocolMajor, 1)
    XCTAssertEqual(hello.cliVersion, "0.101.0")
    XCTAssertTrue(hello.capabilities.contains("send"))
    XCTAssertEqual(hello.limits.stdinLineBytes, 1_048_576)

    guard case .session(let session) = records[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertEqual(session.sessionID, "s1")
    XCTAssertEqual(session.agentSlug, "bot")
    XCTAssertEqual(session.state, "active")
    XCTAssertFalse(session.resumed)
    XCTAssertTrue(session.messages.isEmpty)

    XCTAssertEqual(
      records[2...6].map(Self.eventDescription),
      ["RUN_STARTED", "delta:po", "delta:ng", "end:pong", "RUN_FINISHED"]
    )

    guard case .turnEnd(let turn) = records[7] else { return XCTFail("record 7 is not TURN_END") }
    XCTAssertEqual(turn.opID, "t1")
    XCTAssertEqual(turn.outcome, .finished)
    XCTAssertEqual(turn.requestState, .admitted)
    XCTAssertEqual(turn.remoteState, .stopped)
    XCTAssertTrue(turn.streamComplete)
    XCTAssertEqual(turn.droppedRecords, 0)

    XCTAssertEqual(records[8], .cliExit(reason: "exit", exitCode: 0, sessionID: "s1"))
  }

  func testRejected409GoldenCarriesItsErrorBodyAndTheStaleTargetCancel() throws {
    let records = try ChatFixture.records("rejected_409")

    guard case .turnEnd(let rejected) = records[2] else { return XCTFail("record 2 is not TURN_END") }
    XCTAssertEqual(rejected.outcome, .httpError)
    XCTAssertEqual(rejected.requestState, .rejected)
    XCTAssertEqual(rejected.remoteState, .notStarted)
    XCTAssertEqual(rejected.error?["status"]?.intValue, 409)
    XCTAssertEqual(rejected.error?["body"]?["detail"]?["code"]?.stringValue, "turn_in_flight")

    guard case .cliError(let error) = records[3] else { return XCTFail("record 3 is not CLI_ERROR") }
    XCTAssertEqual(error.opID, "c1")
    XCTAssertEqual(error.op, "cancel")
    XCTAssertEqual(error.code, "stale_target")
  }

  func testTransportUncertainGoldenCarriesTheUncertainOpID() throws {
    let records = try ChatFixture.records("transport_uncertain")

    guard case .turnEnd(let turn) = records[2] else { return XCTFail("record 2 is not TURN_END") }
    XCTAssertEqual(turn.outcome, .transportError)
    XCTAssertEqual(turn.requestState, .admitted)
    XCTAssertEqual(turn.remoteState, .unknown)

    guard case .cliError(let error) = records[3] else { return XCTFail("record 3 is not CLI_ERROR") }
    XCTAssertEqual(error.code, "session_uncertain")
    XCTAssertEqual(error.uncertainOpID, "t1")
  }

  func testFatalVersionFloorGoldenKeepsTheTurnEndThatFollowsTheFatal() throws {
    let records = try ChatFixture.records("fatal_version_floor")

    guard case .fatal(let fatal) = records[8] else { return XCTFail("record 8 is not FATAL") }
    XCTAssertEqual(fatal.code, "version_floor")

    guard case .turnEnd(let turn) = records[9] else { return XCTFail("record 9 is not TURN_END") }
    XCTAssertEqual(turn.outcome, .cancelledLocally)
    XCTAssertEqual(turn.requestState, .unknown)

    XCTAssertEqual(records[10], .cliExit(reason: "fatal", exitCode: 2, sessionID: "s1"))
  }

  func testDeathWithoutExitGoldenEndsWithoutACLIExitRecord() throws {
    let records = try ChatFixture.records("death_without_exit")
    XCTAssertEqual(records.count, 4)
    for record in records {
      if case .cliExit = record { XCTFail("this golden must not contain CLI_EXIT") }
    }
  }

  func testValidationErrorsGoldenKeepsUncorrelatedRejectionsAndTheRejectedOpID() throws {
    let records = try ChatFixture.records("validation_errors")

    guard case .cliError(let notJSON) = records[2] else { return XCTFail("record 2 is not CLI_ERROR") }
    XCTAssertNil(notJSON.opID)
    XCTAssertNil(notJSON.op)
    XCTAssertEqual(notJSON.reason, "not_json_object")

    guard case .opResult(let opID, let op, let result) = records[4] else {
      return XCTFail("record 4 is not OP_RESULT")
    }
    XCTAssertEqual(opID, "dup")
    XCTAssertEqual(op, "history")
    XCTAssertEqual(result["history_truncated"]?.boolValue, false)

    guard case .cliError(let duplicate) = records[5] else { return XCTFail("record 5 is not CLI_ERROR") }
    XCTAssertEqual(duplicate.reason, "duplicate_op_id")
    XCTAssertEqual(duplicate.rejectedOpID, "dup")
  }

  func testBothCancelGoldensDecodeTheSameRecordsInTheirOwnLegalOrder() throws {
    let ackFirst = try ChatFixture.records("cancel_ack_first")
    let endFirst = try ChatFixture.records("cancel_turn_end_first")

    guard case .opResult(let ackOpID, _, let ackResult) = ackFirst[4] else {
      return XCTFail("cancel_ack_first record 4 is not OP_RESULT")
    }
    XCTAssertEqual(ackOpID, "c1")
    XCTAssertEqual(ackResult["request_sent"]?.boolValue, true)
    XCTAssertEqual(ackResult["applied"]?.isNull, true)

    guard case .turnEnd = endFirst[7] else { return XCTFail("cancel_turn_end_first record 7 is not TURN_END") }
    guard case .opResult = endFirst[8] else { return XCTFail("cancel_turn_end_first record 8 is not OP_RESULT") }
  }

  func testHandAuthoredHistoryFixturesDecodeTheirMessagesAndCapMarkers() throws {
    let truncated = try ChatFixture.records("handauthored_history_truncated")
    guard case .session(let capped) = truncated[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertTrue(capped.resumed)
    XCTAssertNil(capped.agentSlug, "agent_slug is null on resume")
    XCTAssertEqual(capped.agentID, "a1")
    XCTAssertTrue(capped.historyTruncated)
    XCTAssertEqual(capped.messages.map(\.id), ["m1", "m2"])
    XCTAssertEqual(capped.messages.map(\.role), ["user", "assistant"])

    let perMessage = try ChatFixture.records("handauthored_history_content_truncated")
    guard case .session(let detail) = perMessage[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertFalse(detail.historyTruncated)
    XCTAssertEqual(detail.messages.map(\.contentTruncated), [false, false, true, false])
    XCTAssertEqual(detail.messages.last?.role, "system")
    XCTAssertTrue(detail.messages[1].content.contains("```next_actions"))
  }

  // MARK: forward compatibility

  func testUnknownRecordTypeIsKeptWithItsRawPayload() {
    let record = ChatRecordDecoder.decode(line: Data(#"{"type":"NOTICE","op_id":null,"x":1}"#.utf8))
    guard case .unknownRecord(let type, let raw) = record else {
      return XCTFail("expected unknownRecord, got \(record)")
    }
    XCTAssertEqual(type, "NOTICE")
    XCTAssertEqual(raw["x"]?.intValue, 1)
  }

  func testUnknownEventTypeIsKeptWithItsRawPayload() {
    let line = #"{"type":"EVENT","op_id":"t1","sse_id":null,"event":{"type":"APPROVAL_REQUEST","id":"r1"}}"#
    guard case .event(let opID, let sseID, let event, _) = ChatRecordDecoder.decode(line: Data(line.utf8))
    else { return XCTFail("expected an event record") }
    XCTAssertEqual(opID, "t1")
    XCTAssertNil(sseID)
    guard case .other(let type, let raw) = event else { return XCTFail("expected .other, got \(event)") }
    XCTAssertEqual(type, "APPROVAL_REQUEST")
    XCTAssertEqual(raw["id"]?.stringValue, "r1")
  }

  func testOversizedEventPayloadBecomesTheTruncatedPlaceholder() {
    let line = #"{"type":"EVENT","op_id":"t1","sse_id":"s1:9","event":{"type":"TOOL_CALL_END","truncated":true,"bytes":5242880}}"#
    guard case .event(_, _, let event, _) = ChatRecordDecoder.decode(line: Data(line.utf8)) else {
      return XCTFail("expected an event record")
    }
    XCTAssertEqual(event, .truncated(type: "TOOL_CALL_END", bytes: 5_242_880))
  }

  func testMalformedLinesAreKeptVerbatimRatherThanDropped() {
    XCTAssertEqual(ChatRecordDecoder.decode(line: Data("not json".utf8)), .malformedLine("not json"))
    XCTAssertEqual(ChatRecordDecoder.decode(line: Data("[1,2]".utf8)), .malformedLine("[1,2]"))
    XCTAssertEqual(ChatRecordDecoder.decode(line: Data(#"{"no":"type"}"#.utf8)), .malformedLine(#"{"no":"type"}"#))

    let invalidUTF8 = Data([0x7B, 0xFF, 0xFE, 0x7D])
    guard case .malformedLine(let description) = ChatRecordDecoder.decode(line: invalidUTF8) else {
      return XCTFail("invalid UTF-8 must decode to malformedLine")
    }
    XCTAssertTrue(description.contains("invalid UTF-8"), description)
  }

  private static func eventDescription(_ record: ChatRecord) -> String {
    guard case .event(_, _, let event, _) = record else { return "not-an-event" }
    switch event {
    case .runStarted: return "RUN_STARTED"
    case .runFinished: return "RUN_FINISHED"
    case .textDelta(let text): return "delta:\(text)"
    case .textEnd(let text): return "end:\(text)"
    case .toolCallStart(let name, _): return "tool:\(name)"
    case .toolCallEnd: return "tool-end"
    case .runError(let message, _): return "error:\(message)"
    case .truncated(let type, let bytes): return "truncated:\(type):\(bytes)"
    case .other(let type, _): return "other:\(type)"
    }
  }
}
