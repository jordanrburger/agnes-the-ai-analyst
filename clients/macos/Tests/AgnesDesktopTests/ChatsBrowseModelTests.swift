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

  /// The real mutation routes return only the fields they changed
  /// (`{"id","pinned"}` — `app/api/chat.py:415`, verified read-only) —
  /// replacing the row outright used to blank this table's own
  /// Title/Agent/Last message/Messages columns for the row just pinned.
  /// `mutate` now merges (`ConversationRow.merging(_:)`, the same helper
  /// `RefreshCoordinator`'s rail splicing uses) instead of replacing.
  func testPinMergesTheMinimalAnswerAndTheOtherColumnsSurvive() async throws {
    let (model, cli) = await loaded()
    // The real wire shape: only id and pinned, nothing else.
    cli.conversationRowResult = .success(ConversationRow(id: "s2", pinned: true))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    XCTAssertEqual(row.title, "Live")
    XCTAssertEqual(row.messageCount, 2)

    await model.setPinned(row, on: true, executable: executable)

    let updated = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    XCTAssertEqual(updated.pinned, true)
    XCTAssertEqual(updated.title, "Live", "the title must survive a minimal {id,pinned} answer")
    XCTAssertEqual(
      updated.messageCount, 2, "the message count must survive a minimal {id,pinned} answer")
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

  // MARK: - Archived rows, mutations and the delete gate

  /// The web withholds Pin/Unpin on an archived row in both directions.
  func testPinIsWithheldOnAnArchivedRow() {
    XCTAssertFalse(ChatsBrowseModel.canPin(ConversationRow(id: "a", archived: true)))
    XCTAssertTrue(ChatsBrowseModel.canPin(ConversationRow(id: "b", archived: false)))
    XCTAssertTrue(ChatsBrowseModel.canPin(ConversationRow(id: "c", archived: nil)))
  }

  /// `setPinned` refuses on an archived row — the model's own backstop,
  /// mirroring `delete`'s `permanent` gate.
  func testSetPinnedIsRefusedOnAnArchivedRow() async throws {
    let (model, cli) = await loaded()
    model.showsArchived = true
    await model.refresh(executable: executable)
    let row = try XCTUnwrap(model.rows.first { $0.id == "s3" })

    await model.setPinned(row, on: true, executable: executable)

    XCTAssertTrue(cli.pinCalls.isEmpty)
  }

  /// Archiving a row the server did NOT already unpin (its returned row
  /// still says `pinned: true`) triggers an explicit follow-up unpin
  /// call, mirroring `chats_page.js:131`.
  func testArchivingAPinnedRowUnpinsItWhenTheServerDidNotAlready() async throws {
    let (model, cli) = await loaded()
    // s1 starts pinned; the archive verb's answer still says pinned: true —
    // the server did not clear it on its own.
    cli.conversationRowResultsQueue = [
      .success(ConversationRow(id: "s1", pinned: true, archived: true)),
      .success(ConversationRow(id: "s1", pinned: false, archived: true)),
    ]
    let row = try XCTUnwrap(model.rows.first { $0.id == "s1" })

    await model.setArchived(row, on: true, executable: executable)

    XCTAssertEqual(cli.archiveCalls.map(\.id), ["s1"])
    XCTAssertEqual(cli.pinCalls.map { ($0.id, $0.pinned) }.map(Pair.init), [Pair("s1", false)])
  }

  /// No extra call needed: a server that already clears
  /// `pinned` on archive gets no follow-up unpin call.
  func testArchivingAPinnedRowMakesNoExtraCallWhenTheServerAlreadyUnpinned() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .success(ConversationRow(id: "s1", pinned: false, archived: true))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s1" })

    await model.setArchived(row, on: true, executable: executable)

    XCTAssertTrue(cli.pinCalls.isEmpty)
  }

  /// An unchanged title is a no-op, mirroring `chats_page.js:205`'s
  /// `title === current` short-circuit.
  func testRenameToTheUnchangedTitleIsANoOp() async throws {
    let (model, cli) = await loaded()
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    await model.rename(row, to: row.title ?? "", executable: executable)
    XCTAssertTrue(cli.renameCalls.isEmpty)
  }

  /// A mutation failure over an already-loaded list must leave `rows`
  /// untouched — the failure surfaces only as `errorMessage`, which the
  /// view then banners over the still-visible rows instead of replacing
  /// them.
  func testMutationFailureOverALoadedListLeavesRowsIntact() async throws {
    let (model, cli) = await loaded()
    let countBefore = model.rows.count
    cli.conversationRowResult = .failure(
      AgnesCLIError.commandFailed(exitCode: 1, standardError: "boom"))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.setPinned(row, on: true, executable: executable)

    XCTAssertEqual(model.rows.count, countBefore)
    XCTAssertNotNil(model.errorMessage)
  }

  /// `setArchived`'s local removal must not fire when the underlying CLI
  /// call failed — a failed archive leaves the row exactly where it was,
  /// not vanished from a list it never actually left.
  func testSetArchivedDoesNotRemoveTheRowWhenTheCLICallFails() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResult = .failure(
      AgnesCLIError.commandFailed(exitCode: 1, standardError: "boom"))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.setArchived(row, on: true, executable: executable)

    XCTAssertTrue(model.rows.contains { $0.id == "s2" })
    XCTAssertNotNil(model.errorMessage)
  }

  /// A successful delete resets `needsCLIUpdate`.
  func testDeleteResetsNeedsCLIUpdateOnSuccess() async throws {
    let (model, cli) = await loaded()
    // Put the model into the needsCLIUpdate state first.
    cli.conversationRowResult = .failure(
      AgnesCLIError.typed(code: "command_unavailable", message: "No such command."))
    let row = try XCTUnwrap(model.rows.first { $0.id == "s2" })
    await model.setPinned(row, on: true, executable: executable)
    XCTAssertTrue(model.needsCLIUpdate)

    await model.delete(row, permanent: false, executable: executable)

    XCTAssertFalse(model.needsCLIUpdate)
  }

  /// `agentLabel` resolves against the roster by id, falls back to the
  /// web's own default label when there is no agent, and to the raw id
  /// when the roster does not recognise it.
  func testAgentLabelResolvesAgainstTheRoster() {
    let agents = [AgentRow(id: "ag_1", slug: "sales", name: "Sales Agent")]
    XCTAssertEqual(
      ChatsBrowseModel.agentLabel(for: ConversationRow(id: "a", agentID: "ag_1"), agents: agents),
      "Sales Agent")
    XCTAssertEqual(
      ChatsBrowseModel.agentLabel(for: ConversationRow(id: "b", agentID: nil), agents: agents),
      Vocabulary.chatsDefaultAgent)
    XCTAssertEqual(
      ChatsBrowseModel.agentLabel(for: ConversationRow(id: "c", agentID: "ag_unknown"), agents: agents),
      "ag_unknown")
  }

  /// `hasMoreRows` reflects the server's real `next_cursor` (via
  /// `listChatSessionsPage`), not a `rows.count == pageSize` guess — it
  /// is what the view uses to show the "Showing the first N
  /// conversations" disclosure and the "Load more" control.
  func testHasMoreRowsReflectsTheServersNextCursor() async {
    let cli = ChatTestCLI()
    cli.sessions = [ConversationRow(id: "s1", archived: false)]
    cli.queueNextCursor("page-2")
    let model = ChatsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertTrue(model.hasMoreRows)

    cli.sessions = [ConversationRow(id: "only-one", archived: false)]
    // No cursor queued this time — the default answer is `nil` (last page).
    await model.refresh(executable: executable)
    XCTAssertFalse(model.hasMoreRows)
  }

  /// `loadMore()` fetches the next page with the server's own cursor and
  /// appends its rows, rather than replacing the list.
  func testLoadMoreAppendsTheNextPageAndAdvancesTheCursor() async {
    let cli = ChatTestCLI()
    cli.sessions = [ConversationRow(id: "s1", archived: false)]
    cli.queueNextCursor("page-2")
    let model = ChatsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertEqual(model.rows.map(\.id), ["s1"])
    XCTAssertTrue(model.hasMoreRows)

    cli.sessions = [ConversationRow(id: "s2", archived: false)]
    // No cursor queued this time: the second page is the last one.
    await model.loadMore(executable: executable)

    XCTAssertEqual(model.rows.map(\.id), ["s1", "s2"])
    XCTAssertFalse(model.hasMoreRows)
    XCTAssertEqual(cli.listChatSessionsCalls.last?.cursor, "page-2")
  }

  /// Exercises `ChatTestCLI.conversationRowResultsQueue` (previously added
  /// but unused): two sequential mutations get two distinguishable
  /// answers.
  func testSequentialMutationsCanGetDistinctQueuedAnswers() async throws {
    let (model, cli) = await loaded()
    cli.conversationRowResultsQueue = [
      .success(ConversationRow(id: "s1", title: "First", archived: false)),
      .success(ConversationRow(id: "s2", title: "Second", archived: false)),
    ]
    let first = try XCTUnwrap(model.rows.first { $0.id == "s1" })
    let second = try XCTUnwrap(model.rows.first { $0.id == "s2" })

    await model.rename(first, to: "renamed once", executable: executable)
    await model.rename(second, to: "renamed twice", executable: executable)

    XCTAssertEqual(model.rows.first { $0.id == "s1" }?.title, "First")
    XCTAssertEqual(model.rows.first { $0.id == "s2" }?.title, "Second")
  }

  /// The archive route answers only the fields it changed
  /// (`{"id", "archived"}`), so whether the row was pinned comes from the
  /// row itself: archiving a pinned conversation still unpins it.
  func testArchivingAPinnedRowUnpinsItWhenTheAnswerOmitsPinned() async {
    let cli = ChatTestCLI()
    cli.setSessions([ConversationRow(id: "s1", title: "T", pinned: true)], forScope: .active)
    let chats = ChatsBrowseModel(cli: cli)
    await chats.refresh(executable: URL(fileURLWithPath: "/tmp/agnes"))
    cli.conversationRowResultsQueue = [
      .success(ConversationRow(id: "s1", archived: true)),
      .success(ConversationRow(id: "s1", pinned: false)),
    ]

    await chats.setArchived(chats.rows[0], on: true, executable: URL(fileURLWithPath: "/tmp/agnes"))

    XCTAssertEqual(cli.pinCalls.map(\.id), ["s1"])
    XCTAssertEqual(cli.pinCalls.map(\.pinned), [false])
  }
}

/// A tiny `Equatable` tuple stand-in — Swift tuples cannot conform to
/// `Equatable` themselves, and this is used only to compare `(id, pinned)`
/// pairs collected from `ChatTestCLI.pinCalls` in one assertion.
private struct Pair: Equatable {
  let id: String
  let pinned: Bool
  init(_ id: String, _ pinned: Bool) { self.id = id; self.pinned = pinned }
  init(_ tuple: (id: String, pinned: Bool)) { self.init(tuple.id, tuple.pinned) }
}
