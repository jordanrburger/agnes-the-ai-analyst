import XCTest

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
