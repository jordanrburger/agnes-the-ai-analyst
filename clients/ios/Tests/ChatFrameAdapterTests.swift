import AgnesCore
import XCTest

@testable import AgnesPhone

final class ChatFrameAdapterTests: XCTestCase {
  private var adapter = ChatFrameAdapter()
  private var reducer = TranscriptReducer()
  private var items: [TranscriptItem] = []

  private func feed(_ json: String) -> [ChatFrameOutput] {
    let frame = try! JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
    let outputs = adapter.adapt(frame)
    for case .event(let event, let raw) in outputs {
      _ = reducer.apply(event, opID: nil, raw: raw, to: &items)
    }
    reducer.flushBufferedText(into: &items)
    return outputs
  }

  func testTokenStreamBuildsOneAnswer() {
    _ = feed(#"{"type":"token","text":"Hel","seq":1}"#)
    _ = feed(#"{"type":"token","text":"lo","seq":2}"#)
    XCTAssertEqual(items.map(\.text), ["Hello"])
    XCTAssertTrue(items[0].isOpen)
    _ = feed(#"{"type":"assistant_message","content":"Hello there","seq":3}"#)
    XCTAssertEqual(items.map(\.text), ["Hello there"])
    XCTAssertFalse(items[0].isOpen)
    XCTAssertEqual(feed(#"{"type":"done","seq":4}"#), [.event(.runFinished, raw: .object(["type": .string("RUN_FINISHED")]))])
  }

  func testToolCallAndResultFoldIntoOneStep() {
    _ = feed(#"{"type":"tool_call","tool":"mcp__agnes__query","args":{"sql":"select 1"},"seq":1}"#)
    _ = feed(#"{"type":"tool_result","tool":"mcp__agnes__query","result":"1 row","seq":2}"#)
    let blocks = ToolSteps.blocks(from: items)
    XCTAssertEqual(blocks.count, 1)
    guard case .steps(_, let steps) = blocks[0] else { return XCTFail("expected a steps block") }
    XCTAssertEqual(steps.map(\.title), ["Query"])
    XCTAssertEqual(steps[0].result, .string("1 row"))
  }

  func testApprovalCardOpensAndResolves() {
    _ = feed(#"{"type":"approval_request","request_id":"r1","tool":"Bash","command":"ls","timeout_seconds":60,"seq":1}"#)
    let card = items.card(requestID: "r1")
    XCTAssertEqual(card?.phase, .awaiting)
    guard case .approval(let request)? = card?.kind else { return XCTFail("expected an approval card") }
    XCTAssertEqual(request.command, "ls")
    _ = feed(#"{"type":"approval_resolved","request_id":"r1","decision":"allow","seq":2}"#)
    XCTAssertEqual(items.card(requestID: "r1")?.phase, .resolved(decision: "allow", answers: [:]))
  }

  func testReplayedCardIsIgnored() {
    _ = feed(#"{"type":"question_request","request_id":"q1","questions":[{"question":"Which?","options":[{"label":"A"}]}],"seq":5}"#)
    XCTAssertEqual(feed(#"{"type":"question_request","request_id":"q1","questions":[{"question":"Which?"}],"seq":3}"#), [])
    XCTAssertEqual(items.filter { $0.kind == .card }.count, 1)
    _ = feed(#"{"type":"question_resolved","request_id":"q1","decision":"answered","answers":{"Which?":"A"},"seq":6}"#)
    XCTAssertEqual(feed(#"{"type":"question_request","request_id":"q1","questions":[{"question":"Which?"}]}"#), [])
    XCTAssertEqual(items.card(requestID: "q1")?.phase, .resolved(decision: "answered", answers: ["Which?": "A"]))
  }

  func testUnknownAndDuplicateFramesAreIgnoredAndAnswersKeepTheCursor() {
    XCTAssertEqual(feed(#"{"type":"session_renamed","title":"x","seq":7}"#), [])
    XCTAssertEqual(feed(#"{"type":"token","text":"late","seq":7}"#), [])
    XCTAssertEqual(feed(#"{"no_type":true}"#), [])
    XCTAssertEqual(
      feed(#"{"type":"user_message_ack","client_msg_id":"c1","message_id":"m1","extra":1}"#),
      [.signal(.acknowledged(clientMsgID: "c1", messageID: "m1", duplicate: false))])
    XCTAssertEqual(adapter.lastSeq, 7)
    XCTAssertEqual(
      feed(#"{"type":"ready","turn_in_flight":true,"heartbeat":true,"seq":8}"#),
      [.signal(.ready(turnInFlight: true))])
    XCTAssertTrue(items.isEmpty)
  }
}
