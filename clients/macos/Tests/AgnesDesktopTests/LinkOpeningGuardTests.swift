import Foundation
import XCTest

@testable import AgnesDesktop

/// A test that references `NSWorkspace` directly can call all the way
/// through to a real browser launch during the test run — exactly what
/// happened here: `SearchModelTests`'s browser-result case called
/// `AppModel.openSearchResult` with no fake installed, which reached
/// `WebLinkOpener.open`'s default `NSWorkspace.shared.open` and actually
/// opened a tab. Every seam that can reach `NSWorkspace` now takes an
/// injectable opener (`WebLinkOpener.open`'s `opener` parameter,
/// `AppModel`'s `linkOpener`) so a test asserts on a recorded call instead.
/// This guard makes that a build-time-adjacent failure rather than
/// something a reviewer has to notice by eye: any test file that mentions
/// `NSWorkspace` again fails the suite.
final class LinkOpeningGuardTests: XCTestCase {
  private static var testsRoot: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("clients/macos/Tests/AgnesDesktopTests")
  }

  func testNoTestFileReferencesNSWorkspace() throws {
    let needle = "NSWorkspace"
    guard
      let enumerator = FileManager.default.enumerator(
        at: Self.testsRoot, includingPropertiesForKeys: nil)
    else {
      XCTFail("could not enumerate \(Self.testsRoot.path)")
      return
    }

    // This file's own doc comment above names `NSWorkspace` on purpose (to
    // explain what the guard is for) — exclude it by filename rather than
    // trying to phrase the comment without the word.
    let selfFileName = URL(fileURLWithPath: #filePath).lastPathComponent

    var offenders: [String] = []
    for case let url as URL in enumerator
    where url.pathExtension == "swift" && url.lastPathComponent != selfFileName {
      let source = try String(contentsOf: url, encoding: .utf8)
      if source.contains(needle) {
        offenders.append(url.lastPathComponent)
      }
    }

    XCTAssertTrue(
      offenders.isEmpty,
      "test file(s) reference \(needle) directly, which can really launch a browser during "
        + "the test run: \(offenders.sorted().joined(separator: ", ")). Inject a fake opener "
        + "instead (WebLinkOpener.open's `opener` parameter, or AppModel's `linkOpener`).")
  }
}
