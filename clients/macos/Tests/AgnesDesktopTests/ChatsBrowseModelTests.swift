import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatsBrowseModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func loaded() async -> (ChatsBrowseModel, ChatTestCLI) {
    let cli = ChatTestCLI()
    cli.sessions = [
      ConversationRow(id: "s1", title: "Pinned", messageCount: 4, pinned: true, archived: false),
      ConversationRow(id: "s2", title: "Live", messageCount: 2, pinned: false, archived: false),
      ConversationRow(id: "s3", title: "Old", messageCount: 9, pinned: false, archived: true),
    ]
    let model = ChatsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    return (model, cli)
  }

  /// Spec 3.5: the same rows as the rail plus the archived filter.
  func testArchivedFilterSwitchesTheList() async {
    let (model, cli) = await loaded()
    XCTAssertEqual(model.rows.map(\.id), ["s1", "s2"])
    XCTAssertEqual(cli.listChatSessionsCalls.last?.scope, .active)

    model.showsArchived = true
    await model.refresh(executable: executable)
    XCTAssertEqual(model.rows.map(\.id), ["s3"])
    XCTAssertEqual(cli.listChatSessionsCalls.last?.scope, .archived)
  }

  /// The page size is a display cap, not a "load more" feature — the
  /// protocol's `listChatSessions` does not yet surface `next_cursor`.
  func testRefreshRequestsOnePageAtTheFixedSize() async {
    let (_, cli) = await loaded()
    XCTAssertEqual(cli.listChatSessionsCalls.last?.limit, ChatsBrowseModel.pageSize)
    XCTAssertNil(cli.listChatSessionsCalls.last?.cursor)
  }

  /// Every row action goes through the CLI and replaces the row with the
  /// server's answer (spec 5.3: "each `--json` returning the updated row").
  func testRowActionsReplaceTheRowWithTheServersAnswer() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .success(
      ConversationRow(id: "s2", title: "Renamed", messageCount: 2, pinned: true, archived: false))

    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    await model.rename(row, to: "Renamed", executable: executable)

    let updated = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    XCTAssertEqual(updated.title, "Renamed")
    XCTAssertEqual(updated.pinned, true)
    XCTAssertEqual(cli.renameCalls.map(\.id), ["s2"])
    XCTAssertEqual(cli.renameCalls.map(\.title), ["Renamed"])
  }

  /// A rename fires `onConversationRenamed` with the server's updated row,
  /// so Task 8 can reconcile the currently open conversation's title.
  func testRenameAnnouncesTheUpdatedRow() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .success(
      ConversationRow(id: "s2", title: "Renamed", archived: false))
    var announced: [ConversationRow] = []
    model.onConversationRenamed = { announced.append($0) }

    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    await model.rename(row, to: "Renamed", executable: executable)

    XCTAssertEqual(announced.map(\.id), ["s2"])
    XCTAssertEqual(announced.map(\.title), ["Renamed"])
  }

  /// A blank or whitespace-only title is never sent to the CLI.
  func testRenameToBlankTitleIsANoOp() async throws {
    let (model, cli) = await loaded()
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    await model.rename(row, to: "   ", executable: executable)
    XCTAssertTrue(cli.renameCalls.isEmpty)
  }

  /// Pin/unpin reaches `pinConversation` with the requested target state.
  func testSetPinnedSendsTheRequestedState() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .success(ConversationRow(id: "s2", pinned: true, archived: false))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.setPinned(row, on: true, executable: executable)

    XCTAssertEqual(cli.pinCalls.map(\.id), ["s2"])
    XCTAssertEqual(cli.pinCalls.map(\.pinned), [true])
    XCTAssertEqual(model.rows.first { $0.id == "s2" }?.pinned, true)
  }

  /// Archiving a row while viewing the active list removes it from `rows`
  /// without waiting for a fresh `refresh` (spec 3.9-style local removal).
  func testArchivingARowLeavesTheActiveList() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .success(ConversationRow(id: "s2", archived: true))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.setArchived(row, on: true, executable: executable)

    XCTAssertFalse(model.rows.contains { $0.id == "s2" })
    XCTAssertEqual(cli.archiveCalls.map(\.id), ["s2"])
    XCTAssertEqual(cli.archiveCalls.map(\.archived), [true])
  }

  /// Unarchiving a row while viewing the Archived list removes it from that
  /// list the same way.
  func testUnarchivingARowLeavesTheArchivedList() async throws {
    let (model, cli) = await loaded()
    model.showsArchived = true
    await model.refresh(executable: executable)
    cli.conversationRowResult = .success(ConversationRow(id: "s3", archived: false))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s3" })

    await model.setArchived(row, on: false, executable: executable)

    XCTAssertFalse(model.rows.contains { $0.id == "s3" })
    XCTAssertEqual(cli.archiveCalls.map(\.archived), [false])
  }

  /// Spec 3.5: "Delete permanently" only from the archived view.
  func testPermanentDeleteIsOnlyOfferedForAnArchivedRow() {
    XCTAssertFalse(
      ChatsBrowseModel.canDeletePermanently(ConversationRow(id: "a", archived: false)))
    XCTAssertTrue(ChatsBrowseModel.canDeletePermanently(ConversationRow(id: "b", archived: true)))
    XCTAssertFalse(
      ChatsBrowseModel.canDeletePermanently(ConversationRow(id: "c", archived: nil)))
  }

  func testDeleteRemovesTheRowAndAnnouncesIt() async throws {
    let (model, cli) = await loaded()
    var deleted: [String] = []
    model.onConversationDeleted = { deleted.append($0) }

    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    await model.delete(row, permanent: false, executable: executable)

    XCTAssertFalse(model.rows.contains { $0.id == "s2" })
    XCTAssertEqual(deleted, ["s2"])
    XCTAssertEqual(cli.deleteCalls.map(\.id), ["s2"])
    XCTAssertEqual(cli.deleteCalls.map(\.permanent), [false])
  }

  /// A permanent-delete request for a row that is not archived never
  /// reaches the CLI — the view is expected to gate the control the same
  /// way, and this is the model's own backstop against that gate slipping.
  func testPermanentDeleteOfANonArchivedRowIsRefused() async throws {
    let (model, cli) = await loaded()
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.delete(row, permanent: true, executable: executable)

    XCTAssertTrue(model.rows.contains { $0.id == "s2" })
    XCTAssertTrue(cli.deleteCalls.isEmpty)
  }

  /// A permanent delete of an archived row is forwarded with `permanent:
  /// true`.
  func testPermanentDeleteOfAnArchivedRowReachesTheCLI() async throws {
    let (model, cli) = await loaded()
    model.showsArchived = true
    await model.refresh(executable: executable)
    let row = try XCTUnwrap(model.rows.first { $0.id == "s3" })

    await model.delete(row, permanent: true, executable: executable)

    XCTAssertFalse(model.rows.contains { $0.id == "s3" })
    XCTAssertEqual(cli.deleteCalls.map(\.permanent), [true])
  }

  /// A CLI predating a row-action subcommand renders the "Update the Agnes
  /// CLI" state rather than a raw usage error (spec 8).
  func testCommandUnavailableRendersTheUpdateCLIState() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .failure(
      AgnesCLIError.typed(code: "command_unavailable", message: "No such command 'pin'."))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.setPinned(row, on: true, executable: executable)

    XCTAssertTrue(model.needsCLIUpdate)
    XCTAssertEqual(model.errorMessage, Vocabulary.desktopUpdateCLI)
  }

  /// A typed authentication error fires `onAuthenticationFailure` so
  /// `AccountModel` can move every screen to the signed-out state.
  func testAuthenticationFailureFiresTheCallback() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    var failures = 0
    model.onAuthenticationFailure = { _ in failures += 1 }
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.setPinned(row, on: true, executable: executable)

    XCTAssertEqual(failures, 1)
    XCTAssertFalse(model.needsCLIUpdate)
    XCTAssertNotNil(model.errorMessage)
  }

  /// A refresh failure is surfaced as `errorMessage`, distinct from
  /// `needsCLIUpdate`.
  func testRefreshFailureSurfacesAsAnErrorMessage() async {
    let cli = ChatTestCLI()
    cli.sessionsError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "boom")
    let model = ChatsBrowseModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertNotNil(model.errorMessage)
    XCTAssertFalse(model.needsCLIUpdate)
    XCTAssertTrue(model.rows.isEmpty)
  }

  /// `invalidate()` bumps the refresh sequence so a `refresh` already in
  /// flight from before a workspace switch cannot land afterward (the same
  /// gap fixed in `AgentsBrowseModel`/`LibraryBrowseModel`).
  func testInvalidateDiscardsAnInFlightRefresh() async {
    let (model, cli) = await loaded()
    cli.blockNextListChatSessions()
    let task = Task { await model.refresh(executable: self.executable) }
    await cli.waitUntilListChatSessionsIsBlocked()

    model.invalidate()
    XCTAssertTrue(model.rows.isEmpty)

    cli.resumeListChatSessions()
    await task.value

    XCTAssertTrue(model.rows.isEmpty, "the superseded refresh's answer must be discarded")
  }

  /// A later `refresh` call always wins over an overlapping earlier one.
  func testOverlappingRefreshesCoalesceToTheLatestRequest() async {
    let cli = ChatTestCLI()
    cli.sessions = [ConversationRow(id: "s1", archived: false)]
    let model = ChatsBrowseModel(cli: cli)
    cli.blockNextListChatSessions()
    let first = Task { await model.refresh(executable: self.executable) }
    await cli.waitUntilListChatSessionsIsBlocked()

    cli.sessions = [ConversationRow(id: "s2", archived: false)]
    await model.refresh(executable: executable)

    cli.resumeListChatSessions()
    await first.value

    XCTAssertEqual(model.rows.map(\.id), ["s2"])
  }
}
