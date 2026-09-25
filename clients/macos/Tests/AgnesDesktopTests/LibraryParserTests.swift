import XCTest

@testable import AgnesDesktop

final class LibraryParserTests: XCTestCase {
  func testParsesTabsSectionsAndRows() throws {
    let model = try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list"))

    XCTAssertEqual(model.generatedFor.accountId, "u_1")
    XCTAssertEqual(model.generatedFor.instanceId, "i_1")
    XCTAssertEqual(model.definitions.metrics, 78)
    XCTAssertEqual(model.definitions.browsePath, "/semantic-layer?tab=all_metrics")
    XCTAssertEqual(model.counts.inStack, 5)
    XCTAssertEqual(model.tabs.map(\.key), ["knowledge", "capabilities"])

    let section = try XCTUnwrap(model.tabs.first?.sections.first)
    XCTAssertEqual(section.label, "Data packages")
    XCTAssertEqual(section.total, 5)

    let crm = try XCTUnwrap(section.rows.first)
    XCTAssertEqual(crm.kind, "data_package")
    XCTAssertEqual(crm.owner.label, "Your workspace")
    XCTAssertEqual(crm.sharing.label, "Shared with you")
    XCTAssertTrue(crm.access.member)
    XCTAssertEqual(crm.access.label, "Your agents use this")
    XCTAssertFalse(crm.access.actions.add.available)
    XCTAssertEqual(crm.access.actions.remove.reason, "required_by_admin")
    XCTAssertEqual(crm.detailPath, "/library/crm")
  }

  /// Spec 5: "unknown fields must be ignored by clients".
  func testIgnoresUnknownFieldsAndMissingOptionalKeys() throws {
    let model = try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list"))
    let web = try XCTUnwrap(model.tabs.first?.sections.first?.rows.last)
    XCTAssertEqual(web.id, "web")
    XCTAssertNil(web.description)
    XCTAssertNil(web.detailPath)
    XCTAssertNil(web.backing)
    XCTAssertEqual(web.access.actions.add.label, "Add to my agents")
  }

  func testRejectsNonObjectOutput() {
    XCTAssertThrowsError(try AgnesCLIOutputParser.parseLibraryList("[]"))
  }
}
