import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

/// Library mutation, upload and detail completions across a workspace
/// change or a newer selection.
@MainActor
final class LibraryWorkspaceIsolationTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private static func model(rowIDs: [String], nextCursor: String? = nil) throws -> LibraryModel {
    let cursor = nextCursor.map { "\"\($0)\"" } ?? "null"
    let rows = rowIDs.map { id in
      """
      {"key": "data_package:\(id)", "kind": "data_package", "id": "\(id)", "name": "\(id)",
       "owner": {"kind": "me", "label": "You", "is_me": true},
       "sharing": {"kind": "private", "label": "Private"},
       "access": {"member": false, "requirement": "none",
         "actions": {"add": {"available": true, "reason": "not_member", "label": "Add to my agents"},
                     "remove": {"available": false, "reason": "not_member"}}}}
      """
    }.joined(separator: ",")
    return try AgnesCLIOutputParser.parseLibraryList(
      """
      {"generated_for": {"account_id": "u_1", "instance_id": "i_1", "credential": "stack_pat"},
       "definitions": {"semantic_models": 0, "metrics": 0, "glossary_terms": 0},
       "counts": {"knowledge": \(rowIDs.count), "capabilities": 0, "in_stack": 0},
       "tabs": [{"key": "knowledge", "label": "Knowledge", "sections": [
         {"key": "data_package", "label": "Data packages", "total": \(rowIDs.count), "rows": [\(rows)]}
       ]}],
       "next_cursor": \(cursor)}
      """)
  }

  private static func memberRow(_ id: String) throws -> LibraryRow {
    try AgnesCLIOutputParser.parseLibraryRow(
      """
      {"key": "data_package:\(id)", "kind": "data_package", "id": "\(id)", "name": "\(id) (old workspace)",
       "owner": {"kind": "me", "label": "You", "is_me": true},
       "sharing": {"kind": "private", "label": "Private"},
       "access": {"member": true, "requirement": "available", "label": "Your agents use this",
         "actions": {"add": {"available": false, "reason": "already_member"},
                     "remove": {"available": true, "reason": "not_required", "label": "Remove"}}}}
      """)
  }

  private static func detail(_ id: String) throws -> LibraryDetail {
    try AgnesCLIOutputParser.parseLibraryDetail(
      #"{"row": {"kind": "data_package", "id": "\#(id)", "name": "\#(id)"}, "detail": {}}"#)
  }

  // MARK: - Workspace changes

  /// An add started in workspace A lands after the switch to workspace B,
  /// whose list happens to hold a row with the same key.
  func testAMutationCompletingAfterAWorkspaceChangeChangesNothing() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(try Self.model(rowIDs: ["web"]))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    let row = try XCTUnwrap(library.currentTab?.sections.first?.rows.first)
    var announced = 0
    library.onMembershipChanged = { announced += 1 }

    cli.blockNext("libraryAdd")
    cli.libraryMutateResult = .success(try Self.memberRow("web"))
    async let added: Void = library.add(row, executable: executable)
    await cli.waitUntilBlocked("libraryAdd")

    library.invalidate()
    XCTAssertFalse(library.isMutating, "workspace B must not wait on workspace A's mutation")
    await library.refresh(executable: executable)

    cli.resume("libraryAdd")
    await added
    let current = try XCTUnwrap(library.currentTab?.sections.first?.rows.first)
    XCTAssertFalse(current.access.member, "workspace A's answer must not be spliced into B")
    XCTAssertEqual(announced, 0)
    XCTAssertNil(library.errorMessage)
  }

  func testAFailedMutationAfterAWorkspaceChangeShowsNoError() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(try Self.model(rowIDs: ["web"]))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    let row = try XCTUnwrap(library.currentTab?.sections.first?.rows.first)

    cli.blockNext("libraryAdd")
    cli.libraryMutateResult = .failure(AgnesCLIError.invalidJSON("workspace A"))
    async let added: Void = library.add(row, executable: executable)
    await cli.waitUntilBlocked("libraryAdd")
    library.invalidate()
    cli.resume("libraryAdd")
    await added

    XCTAssertNil(library.errorMessage)
    XCTAssertFalse(library.isMutating)
  }

  func testAnUploadCompletingAfterAWorkspaceChangeIsNotInserted() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(try Self.model(rowIDs: ["crm"]))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    var announced = 0
    library.onMembershipChanged = { announced += 1 }

    cli.blockNext("libraryUpload")
    cli.libraryMutateResult = .success(try Self.memberRow("uploaded"))
    async let uploaded: Void = library.upload(
      file: URL(fileURLWithPath: "/tmp/notes.md"), executable: executable)
    await cli.waitUntilBlocked("libraryUpload")
    library.invalidate()
    await library.refresh(executable: executable)
    cli.resume("libraryUpload")
    await uploaded

    XCTAssertEqual(library.currentTab?.sections.first?.rows.map(\.id), ["crm"])
    XCTAssertEqual(announced, 0)
  }

  func testADetailCompletingAfterAWorkspaceChangeIsNotShown() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(try Self.model(rowIDs: ["crm"]))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    let row = try XCTUnwrap(library.currentTab?.sections.first?.rows.first)

    cli.setLibraryDetail(.success(try Self.detail("crm")), forID: "crm")
    cli.blockNext("libraryShow")
    async let shown: Void = library.present(row, executable: executable)
    await cli.waitUntilBlocked("libraryShow")
    library.invalidate()
    cli.resume("libraryShow")
    await shown

    XCTAssertNil(library.detail)
    XCTAssertNil(library.presentedRow)
    XCTAssertNil(library.detailError)
  }

  /// Two selections in a row whose answers arrive in reverse order: the
  /// sheet keeps the row selected last.
  func testTheLatestDetailSelectionWinsOverAnOlderSlowerOne() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResult = .success(try Self.model(rowIDs: ["crm", "web"]))
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)
    let rows = try XCTUnwrap(library.currentTab?.sections.first?.rows)
    cli.setLibraryDetail(.success(try Self.detail("crm")), forID: "crm")
    cli.setLibraryDetail(.success(try Self.detail("web")), forID: "web")
    cli.blockNext("libraryShow", count: 2)

    async let first: Void = library.present(rows[0], executable: executable)
    await cli.waitUntilBlocked("libraryShow", count: 1)
    async let second: Void = library.present(rows[1], executable: executable)
    await cli.waitUntilBlocked("libraryShow", count: 2)

    cli.resume("libraryShow", last: true)
    await second
    XCTAssertEqual(library.detail?.detailId, "web")
    cli.resume("libraryShow")
    await first

    XCTAssertEqual(library.presentedRow?.id, "web")
    XCTAssertEqual(library.detail?.detailId, "web", "the older answer must not replace the newer")
  }

  // MARK: - A superseded "Load more"


  func testARefreshOverlappingLoadMoreDoesNotDisablePaging() async throws {
    let cli = ChatTestCLI()
    cli.libraryListResultsQueue = [
      .success(try Self.model(rowIDs: ["crm"], nextCursor: "page-2")),  // refresh
      .success(try Self.model(rowIDs: ["stale"], nextCursor: nil)),  // superseded loadMore
      .success(try Self.model(rowIDs: ["crm"], nextCursor: "page-2")),  // overlapping refresh
      .success(try Self.model(rowIDs: ["web"], nextCursor: nil)),  // the next loadMore
    ]
    let library = LibraryBrowseModel(cli: cli)
    await library.refresh(executable: executable)

    cli.blockNextLibraryList()
    async let superseded: Void = library.loadMore(executable: executable)
    await cli.waitUntilLibraryListIsBlocked()
    await library.refresh(executable: executable)
    cli.resumeLibraryList()
    await superseded

    XCTAssertFalse(library.isLoadingMore, "a superseded page fetch must not leave the spinner on")
    await library.loadMore(executable: executable)
    XCTAssertEqual(library.currentTab?.sections.first?.rows.map(\.id), ["crm", "web"])
    XCTAssertFalse(library.hasMoreRows)
  }

  func testAChatsRefreshOverlappingLoadMoreDoesNotDisablePaging() async {
    let cli = ChatTestCLI()
    cli.setSessions([ConversationRow(id: "s1")], forScope: .active)
    cli.queueNextCursor("page-2")
    let chats = ChatsBrowseModel(cli: cli)
    await chats.refresh(executable: executable)
    XCTAssertTrue(chats.hasMoreRows)

    cli.blockNextListChatSessions()
    async let superseded: Void = chats.loadMore(executable: executable)
    await cli.waitUntilListChatSessionsIsBlocked()
    cli.queueNextCursor("page-2")
    await chats.refresh(executable: executable)
    cli.resumeListChatSessions()
    await superseded

    XCTAssertFalse(chats.isLoadingMore, "a superseded page fetch must not leave the spinner on")
    let callsBefore = cli.listChatSessionsCallCount
    await chats.loadMore(executable: executable)
    XCTAssertEqual(cli.listChatSessionsCallCount, callsBefore + 1, "Load more must work again")
  }
}
