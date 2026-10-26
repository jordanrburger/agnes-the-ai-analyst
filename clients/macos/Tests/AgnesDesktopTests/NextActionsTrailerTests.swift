import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class NextActionsTrailerTests: XCTestCase {

  func testCompleteTrailingBlockBecomesActionsAndLeavesTheAnswerBehind() {
    let source = """
      Revenue grew 12% quarter over quarter.

      ```next_actions
      - Show the top five accounts
      - Chart revenue by month
      ```
      """
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, "Revenue grew 12% quarter over quarter.")
    XCTAssertEqual(result.actions, ["Show the top five accounts", "Chart revenue by month"])
  }

  func testOpenerIsMatchedCaseInsensitivelyAndToleratesTrailingSpacesAndCR() {
    let source = "Answer.\n\n```NEXT_ACTIONS  \r\n- Do a thing\r\n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, "Answer.")
    XCTAssertEqual(result.actions, ["Do a thing"])
  }

  func testUnclosedFenceStaysInTheTextAndYieldsNoActions() {
    let source = "Answer.\n\n```next_actions\n- Half written"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  func testOpenerWithoutANewlineIsNotATrailer() {
    let source = "Answer mentioning ```next_actions inline."
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  func testABlockThatIsNotTrailingIsLeftAloneBecauseContentFollowsIt() {
    let source = "Intro.\n\n```next_actions\n- One\n```\n\nMore prose the model wrote after it."
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  /// The agent reply format puts a `sources` block after `next_actions`:
  /// the actions are still lifted, and the sources stay visible.
  func testActionsFollowedOnlyByASourcesBlockAreLiftedAndTheSourcesStay() {
    let source = "Revenue rose.\n\n```next_actions\n- Compare Q2\n```\n\n```sources\ntable: revenue\n```\n"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.actions, ["Compare Q2"])
    XCTAssertEqual(result.text, "Revenue rose.\n\n```sources\ntable: revenue\n```")
  }

  func testActionsAfterASourcesBlockAreLiftedAndTheSourcesStay() {
    let source = "Revenue rose.\n\n```sources\ntable: revenue\n```\n\n```next_actions\n- Compare Q2\n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.actions, ["Compare Q2"])
    XCTAssertEqual(result.text, "Revenue rose.\n\n```sources\ntable: revenue\n```")
  }

  func testAnUnclosedSourcesBlockAfterTheActionsKeepsEverythingVisible() {
    let source = "Revenue rose.\n\n```next_actions\n- Compare Q2\n```\n\n```sources\ntable: rev"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  func testProseAfterTheSourcesBlockStillMeansTheActionsAreNotTheTrailer() {
    let source = "Intro.\n\n```next_actions\n- One\n```\n```sources\ntable: t\n```\nMore prose."
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  @MainActor
  func testAResumedAssistantMessageInTheReplyFormatGetsItsChips() {
    let message = ChatHistoryMessage(
      id: "m1", role: "assistant",
      content: "Revenue rose.\n\n```next_actions\n- Compare Q2\n```\n\n```sources\ntable: revenue\n```",
      toolCalls: nil, createdAt: nil, contentTruncated: false)
    let item = TranscriptItem(historyMessage: message)
    XCTAssertEqual(item.actions, ["Compare Q2"])
    XCTAssertTrue(item.text.hasSuffix("```sources\ntable: revenue\n```"))
    XCTAssertFalse(item.text.contains("next_actions"))
  }

  func testNonBulletLinesInsideTheBlockAreIgnoredAndBlanksAreSkipped() {
    let source = "Answer.\n\n```next_actions\n- Keep this\nnoise\n\n-   Trim   this   \n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.actions, ["Keep this", "Trim   this"])
  }

  func testAnAnswerThatIsOnlyATrailerCollapsesToEmptyText() {
    let source = "```next_actions\n- Only action\n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, "")
    XCTAssertEqual(result.actions, ["Only action"])
  }

  func testPlainAnswerIsReturnedUnchanged() {
    let result = NextActionsTrailer.parse("Just an answer.")
    XCTAssertEqual(result.text, "Just an answer.")
    XCTAssertTrue(result.actions.isEmpty)
  }
}
