import Foundation
import XCTest

@testable import AgnesCore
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
    XCTAssertEqual(last.tab, LibraryBrowseModel.knowledgeTabKey)
    XCTAssertEqual(last.limit, LibraryBrowseModel.pageSize)
    XCTAssertGreaterThan(cli.libraryQueries.count, 1)
  }

  /// The server intersects every filter token (`app/library_model.py`'s
  /// per-row `all(...)`), so two `kind=` tokens or both `yours`/`shared`
  /// can never match any row — single-select per facet is enforced in
  /// `toggle`. A kind token and an ownership token together are NOT
  /// disjoint (different fields) and both stay selected; `not_added` is
  /// independent of either.
  func testFilterFacetsAreSingleSelectExceptAcrossFacets() async throws {
    let (model, cli) = try await loadedModel()

    // Selecting a second kind clears the first.
    await model.toggle(.kind("data_package"), executable: executable)
    await model.toggle(.kind("skill"), executable: executable)
    XCTAssertEqual(model.filters, [.kind("skill")])

    // Selecting the other ownership token clears the first.
    await model.toggle(.yours, executable: executable)
    XCTAssertEqual(model.filters, [.kind("skill"), .yours])
    await model.toggle(.shared, executable: executable)
    XCTAssertEqual(
      model.filters, [.kind("skill"), .shared],
      "yours and shared must never both be selected — the server intersects them to nothing")

    // A kind AND an ownership token together are fine — one kind token
    // and one ownership token at a time — and not_added is
    // independent of both.
    await model.toggle(.notAdded, executable: executable)
    XCTAssertEqual(model.filters, [.kind("skill"), .shared, .notAdded])

    let last = try XCTUnwrap(cli.libraryQueries.last)
    XCTAssertEqual(Set(last.filters), [.kind("skill"), .shared, .notAdded])

    // Re-selecting the currently-selected value in a facet clears it
    // (the existing toggle-off behaviour), not swapped for anything.
    await model.toggle(.shared, executable: executable)
    XCTAssertEqual(model.filters, [.kind("skill"), .notAdded])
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

  /// Same gap as `AgentsBrowseModel`: `invalidate()` must fence
  /// an in-flight `refresh` from the OLD workspace, so its answer — arriving
  /// after the switch — cannot land under the new one (spec 3.9: "a CLI
  /// configuration switch can never mix workspaces").
  func testInvalidateFencesAnInFlightRefresh() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(
      try AgnesCLIOutputParser.parseLibraryList(CLIFixture.text("handauthored_library_list")))
    let model = LibraryBrowseModel(cli: cli)
    cli.blockNextLibraryList()

    let inFlight = Task { await model.refresh(executable: executable) }
    await cli.waitUntilLibraryListIsBlocked()

    model.invalidate()
    cli.resumeLibraryList()
    await inFlight.value

    XCTAssertNil(model.model, "the superseded workspace's library must not land after invalidate()")
  }

  /// A native search result names a row by its stable cross-kind key; the
  /// Library screen jumps to the right tab and opens the same detail sheet
  /// a row click would (spec 5.9's native-open target).
  func testRevealSelectsTheOwningTabAndPresentsTheRow() async throws {
    let (model, _) = try await loadedModel()
    model.selectedTabKey = LibraryBrowseModel.capabilitiesTabKey

    let found = await model.reveal(rowKey: "data_package:crm", executable: executable)

    XCTAssertTrue(found)
    XCTAssertEqual(model.selectedTabKey, LibraryBrowseModel.knowledgeTabKey)
    XCTAssertEqual(model.presentedRow?.key, "data_package:crm")
  }

  /// A native key naming a row this page never loaded (filtered out, or
  /// simply absent from the fixture) reports `false` rather than silently
  /// doing nothing — `LibraryView` reads that to decide whether to fall
  /// back to the browser destination `AppModel` staged for the same hit.
  func testRevealReportsFalseWhenTheRowIsNotOnTheLoadedPage() async throws {
    let (model, _) = try await loadedModel()

    let found = await model.reveal(rowKey: "plugin:nowhere/ghost", executable: executable)

    XCTAssertFalse(found)
    XCTAssertNil(model.presentedRow, "no sheet should present for a row that was never found")
  }

  /// The tab picker is a fixed two-segment control built from the
  /// catalog and `counts.knowledge`/ `counts.capabilities`, independent
  /// of whatever `tabs` the response happens to carry. Spec 5.1:
  /// "`--tab` restricts the response to that tab" — a response holding
  /// only Knowledge's data must not strand the reader with no way to
  /// reach Capabilities.
  func testTabPickerStaysFixedEvenWhenTheResponseIsRestrictedToOneTab() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(
      try AgnesCLIOutputParser.parseLibraryList(
        #"""
        {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
         "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
         "counts": {"knowledge": 5, "capabilities": 3, "in_stack": 1},
         "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": []}],
         "next_cursor": null}
        """#))
    let model = LibraryBrowseModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertEqual(
      model.tabOptions.map(\.key),
      [LibraryBrowseModel.knowledgeTabKey, LibraryBrowseModel.capabilitiesTabKey])
    XCTAssertEqual(model.tabOptions.first?.count, 5)
    XCTAssertEqual(model.tabOptions.last?.count, 3)

    // The other tab is still selectable even though the loaded response
    // never mentioned it.
    await model.setTab(LibraryBrowseModel.capabilitiesTabKey, executable: executable)
    XCTAssertEqual(model.selectedTabKey, LibraryBrowseModel.capabilitiesTabKey)
  }

  /// The brief says upload "inserts the returned row" — a freshly uploaded
  /// artifact by definition is not already on the page, so it must land in
  /// its kind's section rather than silently vanish behind a replace-only
  /// splice. A second upload with the same key must replace it in place,
  /// not duplicate the row.
  func testUploadInsertsANewRowAndReplacesAnExistingOne() async throws {
    let (model, cli) = try await loadedModel()
    let sectionKey = "data_package"
    let originalSection = try XCTUnwrap(
      model.model?.tabs.first?.sections.first { $0.key == sectionKey })
    let originalCount = originalSection.rows.count
    let originalTotal = originalSection.total

    cli.libraryMutateResult = .success(
      try AgnesCLIOutputParser.parseLibraryRow(
        #"""
        {"key":"data_package:report","kind":"data_package","id":"report","name":"Q3 report",
         "owner":{"kind":"me","label":"You","is_me":true},
         "sharing":{"kind":"private","label":"Private"},
         "access":{"member":true,"requirement":"none",
           "actions":{"add":{"available":false,"reason":"already_member"},
                      "remove":{"available":true,"reason":"not_required","label":"Remove"}}}}
        """#))

    await model.upload(file: URL(fileURLWithPath: "/tmp/report.csv"), executable: executable)

    let afterInsert = try XCTUnwrap(
      model.model?.tabs.first?.sections.first { $0.key == sectionKey })
    XCTAssertEqual(afterInsert.rows.first?.key, "data_package:report")
    XCTAssertEqual(afterInsert.rows.count, originalCount + 1)
    XCTAssertEqual(afterInsert.total, originalTotal + 1)

    cli.libraryMutateResult = .success(
      try AgnesCLIOutputParser.parseLibraryRow(
        #"""
        {"key":"data_package:report","kind":"data_package","id":"report","name":"Q3 report (v2)",
         "owner":{"kind":"me","label":"You","is_me":true},
         "sharing":{"kind":"private","label":"Private"},
         "access":{"member":true,"requirement":"none",
           "actions":{"add":{"available":false,"reason":"already_member"},
                      "remove":{"available":true,"reason":"not_required","label":"Remove"}}}}
        """#))

    await model.upload(file: URL(fileURLWithPath: "/tmp/report.csv"), executable: executable)

    let afterReplace = try XCTUnwrap(
      model.model?.tabs.first?.sections.first { $0.key == sectionKey })
    XCTAssertEqual(afterReplace.rows.count, originalCount + 1, "a re-upload must replace, not duplicate")
    XCTAssertEqual(
      afterReplace.rows.first { $0.key == "data_package:report" }?.name, "Q3 report (v2)")
  }

  /// Refreshes are coalesced — every call actually runs, but a result is
  /// applied only while it is still the latest one requested, so an
  /// overlapping refresh's answer that lands late can never overwrite a
  /// fresher one, and no refresh is simply dropped.
  func testOverlappingRefreshesDiscardTheSupersededResult() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try Self.markerModel(credential: "first")),
      .success(try Self.markerModel(credential: "second")),
    ]
    let model = LibraryBrowseModel(cli: cli)

    cli.blockNextLibraryList()
    let firstTask = Task { await model.refresh(executable: executable) }
    await cli.waitUntilLibraryListIsBlocked()

    model.searchTerm = "second"
    await model.refresh(executable: executable)

    XCTAssertEqual(model.model?.generatedFor.credential, "second")

    // Release the superseded first call; its stale answer must not undo the
    // later one that already landed.
    cli.resumeLibraryList()
    await firstTask.value

    XCTAssertEqual(model.model?.generatedFor.credential, "second")
    XCTAssertEqual(cli.libraryQueries.count, 2)
    XCTAssertEqual(cli.libraryQueries.last?.query, "second")
    XCTAssertFalse(model.isLoading)
  }

  func testAViewCancelledMidLoadLeavesNoErrorAndTheLoadCompletesForTheNextAppearance()
    async throws
  {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(try Self.markerModel(credential: "loaded"))
    let model = LibraryBrowseModel(cli: cli)

    cli.blockNextLibraryList()
    let appearance = Task { await model.ensureLoaded(executable: executable) }
    await cli.waitUntilLibraryListIsBlocked()
    appearance.cancel()
    cli.resumeLibraryList()
    await appearance.value

    XCTAssertNil(model.errorMessage)
    XCTAssertEqual(model.model?.generatedFor.credential, "loaded")
    XCTAssertFalse(model.isLoading)

    await model.ensureLoaded(executable: executable)
    XCTAssertEqual(cli.libraryQueries.count, 1)
  }

  func testIdenticalLoadsCoalesceIntoOneCLICallAndAChangedQuerySupersedes() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try Self.markerModel(credential: "first")),
      .success(try Self.markerModel(credential: "second")),
    ]
    let model = LibraryBrowseModel(cli: cli)

    cli.blockNextLibraryList()
    let firstAppearance = Task { await model.ensureLoaded(executable: executable) }
    await cli.waitUntilLibraryListIsBlocked()
    let sweep = Task { await model.refreshSharingInFlight(executable: executable) }
    let secondAppearance = Task { await model.ensureLoaded(executable: executable) }
    for _ in 0..<20 { await Task.yield() }
    XCTAssertEqual(cli.libraryQueries.count, 1)

    model.searchTerm = "changed"
    await model.ensureLoaded(executable: executable)
    XCTAssertEqual(model.model?.generatedFor.credential, "second")

    cli.resumeLibraryList()
    await firstAppearance.value
    await sweep.value
    await secondAppearance.value

    XCTAssertEqual(cli.libraryQueries.count, 2)
    XCTAssertEqual(cli.libraryQueries.last?.query, "changed")
    XCTAssertEqual(model.model?.generatedFor.credential, "second")
    XCTAssertNil(model.errorMessage)
  }

  func testANewSearchTermDropsTheOldTermsAnswerDuringTheDebounce() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [.success(try Self.markerModel(credential: "old-term"))]
    let model = LibraryBrowseModel(cli: cli)
    model.searchTerm = "old"

    cli.blockNextLibraryList()
    let oldTerm = Task { await model.refresh(executable: executable) }
    await cli.waitUntilLibraryListIsBlocked()
    model.searchTerm = "new"
    model.searchTermChanged(executable: executable)
    cli.resumeLibraryList()
    await oldTerm.value
    model.cancelLoads()

    XCTAssertNil(model.model, "the old term's rows must not land under the new term")
    XCTAssertNil(model.errorMessage)
  }

  func testANewSearchTermDisablesLoadMoreUntilItsFirstPageLands() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(
      try AgnesCLIOutputParser.parseLibraryList(
        CLIFixture.text("handauthored_library_list").replacingOccurrences(
          of: "\"next_cursor\": null", with: "\"next_cursor\": \"page-2\"")))
    let model = LibraryBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertTrue(model.hasMoreRows)

    model.searchTerm = "new"
    model.searchTermChanged(executable: executable)
    let queriesBefore = cli.libraryQueries.count
    await model.loadMore(executable: executable)
    model.cancelLoads()

    XCTAssertFalse(model.hasMoreRows)
    XCTAssertEqual(cli.libraryQueries.count, queriesBefore, "no page of the old cursor is fetched")
  }

  /// A load failure (signed-out, network, server error — anything besides
  /// the missing-command state) must never be indistinguishable from a
  /// genuinely empty library.
  func testLoadFailureIsDistinguishableFromAnEmptyLibrary() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .failure(AgnesCLIError.commandFailed(exitCode: 1, standardError: "offline"))
    let model = LibraryBrowseModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertNil(model.model)
    XCTAssertNotNil(model.errorMessage)
    XCTAssertFalse(model.needsCLIUpdate)
  }

  /// Applying a kind filter must not erase the other kinds from the Filter
  /// menu itself — the menu renders from the last unfiltered response's
  /// section list, not from the (possibly server-restricted) currently
  /// loaded one.
  func testFilterableSectionsSurviveAKindFilterEvenWhenTheServerRestrictsSections() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [.success(try Self.twoSectionModel())]
    cli.libraryListResult = .success(try Self.oneSectionModel())
    let model = LibraryBrowseModel(cli: cli)

    await model.refresh(executable: executable)
    XCTAssertEqual(model.filterableSections.map(\.key).sorted(), ["data_package", "memory_domain"])

    await model.toggle(.kind("data_package"), executable: executable)

    // The loaded page is now restricted to one section (a real server's
    // answer to `--filter kind=data_package`) …
    XCTAssertEqual(model.currentTab?.sections.map(\.key), ["data_package"])
    // … but the Filter menu's own list must still offer the way back.
    XCTAssertEqual(model.filterableSections.map(\.key).sorted(), ["data_package", "memory_domain"])
  }

  private static func markerModel(credential: String) throws -> LibraryModel {
    try AgnesCLIOutputParser.parseLibraryList(
      """
      {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "\(credential)"},
       "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
       "counts": {"knowledge": 0, "capabilities": 0, "in_stack": 0},
       "tabs": [], "next_cursor": null}
      """)
  }

  private static func twoSectionModel() throws -> LibraryModel {
    try AgnesCLIOutputParser.parseLibraryList(
      #"""
      {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
       "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
       "counts": {"knowledge": 2, "capabilities": 0, "in_stack": 0},
       "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
         {"key": "data_package", "label": "Data packages", "total": 1, "rows": [
           {"key": "data_package:crm", "kind": "data_package", "id": "crm", "name": "CRM",
            "owner": {"kind": "me", "label": "You", "is_me": true},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {"member": false, "requirement": "none",
              "actions": {"add": {"available": true, "reason": "not_member", "label": "Add to my agents"},
                          "remove": {"available": false, "reason": "not_member"}}}}
         ]},
         {"key": "memory_domain", "label": "Memory", "total": 1, "rows": [
           {"key": "memory_domain:notes", "kind": "memory_domain", "id": "notes", "name": "Notes",
            "owner": {"kind": "me", "label": "You", "is_me": true},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {"member": false, "requirement": "none",
              "actions": {"add": {"available": true, "reason": "not_member", "label": "Add to my agents"},
                          "remove": {"available": false, "reason": "not_member"}}}}
         ]}
       ]}],
       "next_cursor": null}
      """#)
  }

  /// `loadMore()` fetches the next page (the same query, `--cursor
  /// <next_cursor>`) and appends the new page's rows to the existing ones
  /// per section, taking each section's fresher `total` — never replacing
  /// the page outright.
  func testLoadMoreAppendsRowsPerSectionAndAdvancesTheCursor() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try Self.pagedModel(rowID: "crm", nextCursor: "page-2")),
      .success(try Self.pagedModel(rowID: "web", nextCursor: nil)),
    ]
    let model = LibraryBrowseModel(cli: cli)
    await model.refresh(executable: executable)

    XCTAssertTrue(model.hasMoreRows)
    let firstPageRows = try XCTUnwrap(model.currentTab?.sections.first?.rows)
    XCTAssertEqual(firstPageRows.map(\.id), ["crm"])

    await model.loadMore(executable: executable)

    XCTAssertFalse(model.hasMoreRows)
    let mergedRows = try XCTUnwrap(model.currentTab?.sections.first?.rows)
    XCTAssertEqual(mergedRows.map(\.id), ["crm", "web"])
    XCTAssertEqual(cli.libraryQueries.last?.cursor, "page-2")
  }

  private static func pagedModel(rowID: String, nextCursor: String?) throws -> LibraryModel {
    let cursorJSON = nextCursor.map { "\"\($0)\"" } ?? "null"
    return try AgnesCLIOutputParser.parseLibraryList(
      """
      {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
       "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
       "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 0},
       "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
         {"key": "data_package", "label": "Data packages", "total": 2, "rows": [
           {"key": "data_package:\(rowID)", "kind": "data_package", "id": "\(rowID)", "name": "\(rowID)",
            "owner": {"kind": "me", "label": "You", "is_me": true},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {"member": false, "requirement": "none",
              "actions": {"add": {"available": true, "reason": "not_member", "label": "Add to my agents"},
                          "remove": {"available": false, "reason": "not_member"}}}}
         ]}
       ]}],
       "next_cursor": \(cursorJSON)}
      """)
  }

  private static func oneSectionModel() throws -> LibraryModel {
    try AgnesCLIOutputParser.parseLibraryList(
      #"""
      {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
       "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
       "counts": {"knowledge": 1, "capabilities": 0, "in_stack": 0},
       "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
         {"key": "data_package", "label": "Data packages", "total": 1, "rows": [
           {"key": "data_package:crm", "kind": "data_package", "id": "crm", "name": "CRM",
            "owner": {"kind": "me", "label": "You", "is_me": true},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {"member": false, "requirement": "none",
              "actions": {"add": {"available": true, "reason": "not_member", "label": "Add to my agents"},
                          "remove": {"available": false, "reason": "not_member"}}}}
         ]}
       ]}],
       "next_cursor": null}
      """#)
  }

  private static func sectionPage(kind: String, rowID: String, nextCursor: String?) throws -> LibraryModel {
    let cursorJSON = nextCursor.map { "\"\($0)\"" } ?? "null"
    return try AgnesCLIOutputParser.parseLibraryList(
      """
      {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
       "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
       "counts": {"knowledge": 2, "capabilities": 0, "in_stack": 0},
       "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
         {"key": "\(kind)", "label": "\(kind)", "total": 1, "rows": [
           {"key": "\(kind):\(rowID)", "kind": "\(kind)", "id": "\(rowID)", "name": "\(rowID)",
            "owner": {"kind": "me", "label": "You", "is_me": true},
            "sharing": {"kind": "private", "label": "Private"},
            "access": {"member": false, "requirement": "none",
              "actions": {"add": {"available": true, "reason": "not_member"},
                          "remove": {"available": false, "reason": "not_member"}}}}
         ]}
       ]}],
       "next_cursor": \(cursorJSON)}
      """)
  }

  /// The server lists only sections with rows on each page, so a section can
  /// first appear on a later page; its rows must be kept, not dropped while
  /// the cursor moves past them.
  func testLoadMoreKeepsASectionThatFirstAppearsOnALaterPage() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try Self.sectionPage(kind: "data_package", rowID: "crm", nextCursor: "page-2")),
      .success(try Self.sectionPage(kind: "recipe", rowID: "weekly", nextCursor: nil)),
    ]
    let model = LibraryBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    await model.loadMore(executable: executable)

    let sections = try XCTUnwrap(model.currentTab?.sections)
    XCTAssertEqual(sections.map(\.key), ["data_package", "recipe"])
    XCTAssertEqual(sections.last?.rows.map(\.id), ["weekly"])
    XCTAssertFalse(model.hasMoreRows)
  }
}
