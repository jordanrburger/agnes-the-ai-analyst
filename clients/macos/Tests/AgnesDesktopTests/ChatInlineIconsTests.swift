import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class ChatInlineIconsTests: XCTestCase {
  func testKnownTokensBecomeSymbolsAndUnknownOnesStayText() {
    XCTAssertEqual(
      ChatInlineIcons.segments("`icon:database` **Data** and icon:rocket then icon:unicorn"),
      [.icon("cylinder"), .text(" **Data** and "), .icon("paperplane"), .text(" then icon:unicorn")])
  }

}
