import AgnesCore
import XCTest

@testable import AgnesPhone

final class ChatImageRedirectTests: XCTestCase {
  func testFollowsOnlySameOriginRedirects() {
    let source = URL(string: "https://agnes.example/redirect-to-image")!
    let inside = URLRequest(url: URL(string: "https://agnes.example/api/images/1.png")!)
    XCTAssertEqual(SameOriginRedirects.redirected(inside, from: source), inside)
    for target in [
      "https://external.example/pixel.png", "http://agnes.example/api/images/1.png",
      "https://agnes.example:8443/api/images/1.png",
    ] {
      XCTAssertNil(SameOriginRedirects.redirected(URLRequest(url: URL(string: target)!), from: source), target)
    }
    XCTAssertNil(SameOriginRedirects.redirected(inside, from: nil))
  }
}

final class AreaChartStackingTests: XCTestCase {
  func testOnlyAStackedBarChartStacksItsSeries() {
    XCTAssertFalse(ChartPlot.stacksSeries(.area))
    XCTAssertFalse(ChartPlot.stacksSeries(.bar))
    XCTAssertFalse(ChartPlot.stacksSeries(.line))
    XCTAssertTrue(ChartPlot.stacksSeries(.stacked))
  }
}
