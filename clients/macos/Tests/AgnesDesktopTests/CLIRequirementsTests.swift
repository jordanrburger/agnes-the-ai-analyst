import XCTest

@testable import AgnesDesktop

final class CLIRequirementsTests: XCTestCase {
  func testParsesTheVersionStringTheCLIPrints() throws {
    XCTAssertEqual(AgnesCLIVersion("agnes, version 0.102.3"), AgnesCLIVersion(0, 102, 3))
    XCTAssertEqual(AgnesCLIVersion("0.102.3"), AgnesCLIVersion(0, 102, 3))
    XCTAssertEqual(AgnesCLIVersion("agnes 1.0.0-rc1"), AgnesCLIVersion(1, 0, 0))
    XCTAssertNil(AgnesCLIVersion("not a version"))
  }

  func testOrdersVersions() throws {
    XCTAssertLessThan(AgnesCLIVersion(0, 101, 9), AgnesCLIVersion(0, 102, 0))
    XCTAssertLessThan(AgnesCLIVersion(0, 102, 0), AgnesCLIVersion(1, 0, 0))
  }

  func testEveryCommandHasAMinimumAndIsGatedOnIt() throws {
    for command in CLICommandRequirement.allCases {
      XCTAssertFalse(
        CLIRequirements.isSatisfied(command, by: AgnesCLIVersion(0, 1, 0)),
        "\(command.rawValue) must not be satisfied by an ancient CLI")
      XCTAssertTrue(
        CLIRequirements.isSatisfied(command, by: AgnesCLIVersion(99, 0, 0)),
        "\(command.rawValue) must be satisfied by a newer CLI")
    }
  }

  /// An unreadable `--version` must not silently unlock every surface.
  func testUnknownVersionSatisfiesNothing() throws {
    XCTAssertFalse(CLIRequirements.isSatisfied(.libraryList, by: nil))
  }
}
