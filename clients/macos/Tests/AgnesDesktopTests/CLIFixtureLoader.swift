import Foundation
import XCTest

/// Loads a hand-authored `--json` fixture for a step-1 CLI command.
///
/// These match spec section 5's shapes exactly. When step 1 records its
/// goldens under `tests/fixtures/cli/`, replace each body with the recorded
/// one and drop the `handauthored_` prefix.
enum CLIFixture {
  static func text(_ name: String) throws -> String {
    let url = try XCTUnwrap(
      Bundle.module.url(forResource: "Fixtures/\(name)", withExtension: "json"),
      "fixture \(name).json is missing from the test bundle"
    )
    return try String(contentsOf: url, encoding: .utf8)
  }
}
