import XCTest

@testable import AgnesCore

final class TranscriptReducerTests: XCTestCase {
  private func decoded(_ json: String) throws -> (AGUIEvent, JSONValue) {
    let raw = try JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
    return (AGUIEvent.decode(raw), raw)
  }

  private func apply(
    _ json: String, opID: String? = "t1", reducer: inout TranscriptReducer,
    items: inout [TranscriptItem]
  ) throws -> TranscriptEffects {
    let (event, raw) = try decoded(json)
    return reducer.apply(event, opID: opID, raw: raw, to: &items)
  }

  func testAStreamedAnswerIsHeldUntilFlushedThenClosedAndTaggedByTheTurnEnd() throws {
    var reducer = TranscriptReducer()
    var items = [TranscriptItem(id: "t1", kind: .user, role: "user", text: "hi")]

    _ = try apply(
      #"{"type":"TEXT_MESSAGE_CONTENT","delta":"Hel"}"#, reducer: &reducer, items: &items)
    _ = try apply(
      #"{"type":"TEXT_MESSAGE_CONTENT","delta":"lo"}"#, reducer: &reducer, items: &items)
    XCTAssertEqual(items.last?.text, "")
    XCTAssertTrue(reducer.hasBufferedText)

    reducer.flushBufferedText(into: &items)
    XCTAssertEqual(items.last?.text, "Hello")
    XCTAssertEqual(items.last?.byteCount, 5)

    _ = try apply(
      "{\"type\":\"TEXT_MESSAGE_END\",\"content\":\"Hello.\\n\\n```next_actions\\n- More\\n```\"}",
      reducer: &reducer, items: &items)
    XCTAssertEqual(items.last?.text, "Hello.")
    XCTAssertEqual(items.last?.actions, ["More"])
    XCTAssertEqual(items.last?.isOpen, false)

    _ = reducer.finishTurn(
      opID: "t1", tags: ["possibly incomplete"], markPersisted: true, items: &items)
    XCTAssertEqual(items.map(\.tags), [["possibly incomplete"], ["possibly incomplete"]])
    XCTAssertTrue(items.allSatisfy(\.isPersisted))
    XCTAssertNil(reducer.turnAgentItemID)
  }

  func testACardRequestSealsTheOpenBubbleAndTheFinalTextDropsTheSealedPart() throws {
    var reducer = TranscriptReducer()
    var items = [TranscriptItem(id: "t1", kind: .user, role: "user", text: "go")]

    _ = try apply(
      #"{"type":"TEXT_MESSAGE_CONTENT","delta":"Checking."}"#, reducer: &reducer, items: &items)
    let requested = try apply(
      #"{"type":"APPROVAL_REQUEST","request_id":"r1","tool":"bash","timeout_seconds":30}"#,
      reducer: &reducer, items: &items)

    XCTAssertEqual(requested.openedCards.map(\.requestID), ["r1"])
    XCTAssertEqual(items.map(\.kind), [.user, .agent, .card])
    XCTAssertEqual(items[1].text, "Checking.")
    XCTAssertEqual(reducer.sealedAgentItemIDs, [items[1].id])

    _ = try apply(
      #"{"type":"TEXT_MESSAGE_END","content":"Checking. Done."}"#, reducer: &reducer,
      items: &items)
    XCTAssertEqual(items.last?.text, "Done.")

    let finished = try apply(
      #"{"type":"RUN_FINISHED"}"#, reducer: &reducer, items: &items)
    XCTAssertEqual(finished.retiredCardRequestIDs, ["r1"])
    XCTAssertEqual(items.card(requestID: "r1")?.phase, .retired)
  }

  func testACardDeliveryFailureClosesOnlyThatCard() throws {
    var reducer = TranscriptReducer()
    var items: [TranscriptItem] = []
    _ = try apply(
      #"{"type":"APPROVAL_REQUEST","request_id":"r1","tool":"bash"}"#, reducer: &reducer, items: &items)
    _ = try apply(
      #"{"type":"APPROVAL_REQUEST","request_id":"r2","tool":"bash"}"#, reducer: &reducer, items: &items)

    let failed = try apply(
      #"{"type":"RUN_ERROR","message":"not delivered","code":"engine_approval_failed","request_id":"r1","card_state":"delivery_failed"}"#,
      reducer: &reducer, items: &items)
    XCTAssertEqual(failed.settledCardRequestIDs, ["r1"])
    XCTAssertEqual(failed.retiredCardRequestIDs, [])
    XCTAssertEqual(items.card(requestID: "r1")?.phase, .deliveryFailed)
    XCTAssertEqual(items.card(requestID: "r2")?.phase, .awaiting)

    let unrelated = try apply(
      #"{"type":"RUN_ERROR","message":"answer refused","code":"busy","request_id":"r2"}"#,
      reducer: &reducer, items: &items)
    XCTAssertEqual(unrelated.settledCardRequestIDs, [])
    XCTAssertEqual(unrelated.retiredCardRequestIDs, [])
    XCTAssertEqual(items.card(requestID: "r2")?.phase, .awaiting)

    let ended = try apply(
      #"{"type":"RUN_ERROR","message":"engine failed"}"#, reducer: &reducer, items: &items)
    XCTAssertEqual(ended.retiredCardRequestIDs, ["r2"])
    XCTAssertEqual(items.card(requestID: "r2")?.phase, .retired)
  }

  func testAnOversizedPayloadPlaceholderAndAnUnknownEventAreKeptAsActivity() throws {
    var reducer = TranscriptReducer()
    var items: [TranscriptItem] = []

    _ = try apply(
      #"{"type":"TOOL_CALL_END","truncated":true,"bytes":9000}"#, reducer: &reducer,
      items: &items)
    _ = try apply(#"{"type":"SOMETHING_NEW"}"#, reducer: &reducer, items: &items)

    XCTAssertEqual(items.map(\.kind), [.activity, .activity])
    XCTAssertEqual(items.map(\.text), ["TOOL_CALL_END payload dropped (9000 bytes)", "Event: SOMETHING_NEW"])
  }

  func testPaletteHexParsingRejectsAnythingButSixHexDigits() {
    XCTAssertEqual(RGBColor(hex: "ffffff"), RGBColor(red: 1, green: 1, blue: 1))
    XCTAssertNil(RGBColor(hex: "fff"))
    XCTAssertNil(RGBColor(hex: "zzzzzz"))
    XCTAssertNil(RGBColor(hex: "12345z"))
    XCTAssertNil(RGBColor(hex: "+12345"))
    XCTAssertNotNil(AgnesPalette.canvas.lightRGB)
    XCTAssertNotNil(AgnesPalette.canvas.darkRGB)
  }
}
