import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class LibraryBrowseModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func loadedModel() async throws -> (LibraryBrowseModel, ChatTestCLI) {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(
      try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list")))
    let model = LibraryBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    return (model, cli)
  }

  /// Spec 3.3: the pill when the row is a member, the button when
  /// `actions.add.available`, a lock with the server's reason label when
  /// neither — and the server's label always wins over any local text.
  func testAccessCellIsDerivedFromTheStructuredModel() async throws {
    let (model, _) = try await loadedModel()
    let rows = try XCTUnwrap(model.model?.tabs.first?.sections.first?.rows)

    guard case .memberPill(let pill) = LibraryBrowseModel.cell(for: rows[0].access) else {
      return XCTFail("a member row must render the pill")
    }
    XCTAssertEqual(pill, "Your agents use this")

    guard case .addButton(let label) = LibraryBrowseModel.cell(for: rows[1].access) else {
      return XCTFail("an addable row must render the button")
    }
    XCTAssertEqual(label, "Add to my agents")

    let locked = LibraryAccess(
      member: false, requirement: "none", label: nil,
      actions: LibraryAccessActions(
        add: LibraryAction(available: false, reason: "admin_only", label: "Admins only"),
        remove: LibraryAction(available: false, reason: "admin_only", label: nil)))
    guard case .locked(let reason) = LibraryBrowseModel.cell(for: locked) else {
      return XCTFail("a non-member, non-addable row must render the lock")
    }
    XCTAssertEqual(reason, "Admins only")
  }

  /// A row whose `member` is true but whose server label is missing still
  /// renders the web's default pill text from the catalog, never an empty pill.
  func testMemberPillFallsBackToTheCatalogLabel() {
    let access = LibraryAccess(
      member: true, requirement: "required", label: nil,
      actions: LibraryAccessActions(
        add: LibraryAction(available: false, reason: "already_member", label: nil),
        remove: LibraryAction(available: false, reason: "required_by_admin", label: nil)))
    guard case .memberPill(let pill) = LibraryBrowseModel.cell(for: access) else {
      return XCTFail("expected the pill")
    }
    XCTAssertEqual(pill, Vocabulary.libraryAccessInStack)
  }

  /// Spec 3.3: search is server-side through `library list --query`; the
  /// filter subset, the sort and the "Agents use it" toggle are query
  /// parameters, not a client-side filter over an already-fetched page.
  func testEveryControlGoesBackToTheServer() async throws {
    let (model, cli) = try await loadedModel()

    model.searchTerm = "crm"
    await model.refresh(executable: executable)
    await model.toggle(.notAdded, executable: executable)
    await model.setAgentsUseItOnly(true, executable: executable)
    model.sort = .nameAsc
    await model.refresh(executable: executable)

    let last = try XCTUnwrap(cli.libraryQueries.last)
    XCTAssertEqual(last.query, "crm")
    XCTAssertTrue(last.filters.contains(.notAdded))
    XCTAssertTrue(last.inStack)
    XCTAssertEqual(last.sort, .nameAsc)
    XCTAssertGreaterThan(cli.libraryQueries.count, 1)
  }

  /// Spec 5.2: "The server re-authorizes and returns the authoritative
  /// resulting row" — the desktop renders that row, it does not flip a local
  /// boolean.
  func testAddReplacesTheRowWithTheServersAnswerAndAnnouncesTheChange() async throws {
    let (model, cli) = try await loadedModel()
    let row = try XCTUnwrap(model.model?.tabs.first?.sections.first?.rows[1])
    XCTAssertFalse(row.access.member)

    var announced = 0
    model.onMembershipChanged = { announced += 1 }
    cli.libraryMutateResult = .success(
      try AgnesCLIOutputParser.parseLibraryRow(
        #"""
        {"key":"data_package:web","kind":"data_package","id":"web","name":"Web sessions",
         "owner":{"kind":"me","label":"You","is_me":true},
         "sharing":{"kind":"private","label":"Private"},
         "access":{"member":true,"requirement":"available","label":"Your agents use this",
           "actions":{"add":{"available":false,"reason":"already_member"},
                      "remove":{"available":true,"reason":"not_required","label":"Remove"}}}}
        """#))

    await model.add(row, executable: executable)

    let updated = try XCTUnwrap(
      model.model?.tabs.first?.sections.first?.rows.first { $0.key == "data_package:web" })
    XCTAssertTrue(updated.access.member)
    XCTAssertTrue(updated.access.actions.remove.available)
    XCTAssertEqual(announced, 1)
  }

  /// Spec 8: a missing command shows the update state for this surface only.
  func testMissingCommandShowsTheUpdateState() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .failure(
      AgnesCLIError.typed(code: AgnesCLIError.commandUnavailableCode, message: "No such command"))
    let model = LibraryBrowseModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertTrue(model.needsCLIUpdate)
    XCTAssertEqual(model.errorMessage, Vocabulary.desktopUpdateCLI)
  }

  /// Spec 3.9: a workspace change drops the cache before any refresh.
  func testInvalidateDropsEverything() async throws {
    let (model, _) = try await loadedModel()
    XCTAssertNotNil(model.model)
    model.invalidate()
    XCTAssertNil(model.model)
    XCTAssertNil(model.detail)
    XCTAssertNil(model.errorMessage)
  }

  /// A native search result names a row by its stable cross-kind key; the
  /// Library screen jumps to the right tab and opens the same detail sheet
  /// a row click would (spec 5.9's native-open target).
  func testRevealSelectsTheOwningTabAndPresentsTheRow() async throws {
    let (model, _) = try await loadedModel()
    model.selectedTabKey = LibraryBrowseModel.capabilitiesTabKey

    await model.reveal(rowKey: "data_package:crm", executable: executable)

    XCTAssertEqual(model.selectedTabKey, LibraryBrowseModel.knowledgeTabKey)
    XCTAssertEqual(model.presentedRow?.key, "data_package:crm")
  }
}
