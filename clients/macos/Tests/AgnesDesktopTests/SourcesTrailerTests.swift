import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class SourcesTrailerTests: XCTestCase {
  func testTheBlockLeavesTheAnswerAndItsClaimsAreParsed() throws {
    let answer = """
      Headcount is 42.

      ```sources
      table: hr_headcount
      metric: headcount/active
      assumption: active employees only | origin: question | why: you asked about "the team"
      assumption: fiscal year | judgement | why: no calendar given | the default
      assumption: contractors excluded
      bogus: nothing
      ```
      """

    let parsed = SourcesTrailer.parse(answer)

    XCTAssertEqual(parsed.text, "Headcount is 42.")
    let block = try XCTUnwrap(parsed.block)
    XCTAssertEqual(block.provenance.map(\.ref), ["hr_headcount", "headcount/active"])
    XCTAssertEqual(block.assumptions.map(\.ref), [
      "active employees only", "fiscal year | judgement", "contractors excluded",
    ])
    XCTAssertEqual(block.assumptions.map(\.origin), ["user", nil, nil])
    XCTAssertEqual(block.assumptions[0].why, #"you asked about "the team""#)
    XCTAssertEqual(block.assumptions[1].why, "no calendar given | the default")
    XCTAssertEqual(block.judgedCount, 0)
  }

  func testAnUnterminatedFenceIsNotABlock() {
    let answer = "Partial answer\n```sources\ntable: orders"
    let parsed = SourcesTrailer.parse(answer)
    XCTAssertEqual(parsed.text, answer)
    XCTAssertNil(parsed.block)
  }

  func testToolStepsGroupOneTurnsCallsAndHumanizeMCPNames() {
    let items = [
      TranscriptItem(id: "u", kind: .user, role: "user", text: "q"),
      TranscriptItem(id: "c1", kind: .activity, role: ToolSteps.callRole, text: "mcp__host__stack_browse"),
      TranscriptItem(id: "r1", kind: .activity, role: ToolSteps.resultRole, text: "Tool result", raw: .string("ok")),
      TranscriptItem(id: "c2", kind: .activity, role: ToolSteps.callRole, text: "agnes_query"),
      TranscriptItem(id: "a", kind: .agent, role: "assistant", text: "answer"),
    ]

    let blocks = ToolSteps.blocks(from: items)

    XCTAssertEqual(blocks.map(\.id), ["u", "steps-c1", "a"])
    guard case .steps(_, let steps) = blocks[1] else { return XCTFail("expected one steps group") }
    XCTAssertEqual(steps.map(\.title), ["Stack browse", "Agnes query"])
    XCTAssertEqual(steps[0].result, .string("ok"))
  }
}
