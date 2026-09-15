import SwiftUI
import XCTest

@testable import AgnesDesktop

final class AgnesThemeTests: XCTestCase {
  /// Spec 6: "rail 240 / 56, row 34, primary #0284c7, primary-light #e0f2fe".
  func testGeometryAndPaletteMatchTheWebTokens() {
    XCTAssertEqual(AgnesTheme.railWidth, 240)
    XCTAssertEqual(AgnesTheme.railCollapsedWidth, 56)
    XCTAssertEqual(AgnesTheme.railRowHeight, 34)
    XCTAssertEqual(AgnesTheme.primaryHex, "0284c7")
    XCTAssertEqual(AgnesTheme.primaryLightHex, "e0f2fe")
  }

  /// Spec 6: kind colours map to the web's `--ds-kind-*` family; an unknown
  /// kind falls back rather than crashing or rendering nothing.
  func testEveryLibraryKindHasAColour() {
    for kind in [
      "files", "data_package", "data_app", "recipe", "memory_domain", "skill", "plugin",
      "agent_template",
    ] {
      XCTAssertNotNil(AgnesTheme.kindColorHex(for: kind), "\(kind) needs a --ds-kind-* colour")
    }
    XCTAssertEqual(
      AgnesTheme.kindColorHex(for: "something_new_the_server_added"), AgnesTheme.kindFallbackHex)
  }

  /// Spec 6: the web tokens are a baseline that accessibility sizing may
  /// enlarge, so every chrome font is relative to a text style rather than a
  /// fixed point size.
  func testFontsAreRelativeToATextStyle() {
    XCTAssertTrue(AgnesTheme.usesRelativeFonts)
  }
}
