import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

/// The Library workspace-change guard, applied to the Chats page: a pin, rename, archive or delete
/// still running when the workspace changes must not touch the next
/// workspace's rows, fire its callbacks into the rail, issue a follow-up
/// call, surface an error, or keep the mutation lock.
@MainActor
final class ChatsWorkspaceIsolationTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  /// Workspace A's list holds "s1"; after the switch, workspace B's list
  /// happens to hold a row with the same id.
  private func world() async -> (ChatsBrowseModel, ChatTestCLI, ConversationRow) {
    let cli = ChatTestCLI()
    cli.setSessions([ConversationRow(id: "s1", title: "A", pinned: false)], forScope: .active)
    let chats = ChatsBrowseModel(cli: cli)
    await chats.refresh(executable: executable)
    return (chats, cli, chats.rows[0])
  }

  private func switchWorkspace(_ chats: ChatsBrowseModel, _ cli: ChatTestCLI) async {
    chats.invalidate()
    XCTAssertFalse(chats.isMutating, "workspace B must not wait on workspace A's mutation")
    cli.setSessions([ConversationRow(id: "s1", title: "B", pinned: false)], forScope: .active)
    await chats.refresh(executable: executable)
  }

  private func assertBUntouched(_ chats: ChatsBrowseModel, file: StaticString = #filePath, line: UInt = #line) {
    XCTAssertEqual(chats.rows.map(\.id), ["s1"], file: file, line: line)
    XCTAssertEqual(chats.rows.first?.title, "B", file: file, line: line)
    XCTAssertEqual(chats.rows.first?.pinned, false, file: file, line: line)
    XCTAssertNil(chats.errorMessage, file: file, line: line)
  }

  func testAPinCompletingAfterAWorkspaceChangeChangesNothing() async {
    let (chats, cli, row) = await world()
    var fired = 0
    chats.onConversationPinnedOrArchived = { _ in fired += 1 }
    cli.conversationRowResult = .success(ConversationRow(id: "s1", pinned: true))
    cli.blockNext("pinConversation")
    async let pinned: Void = chats.setPinned(row, on: true, executable: executable)
    await cli.waitUntilBlocked("pinConversation")
    await switchWorkspace(chats, cli)
    cli.resume("pinConversation")
    await pinned

    assertBUntouched(chats)
    XCTAssertEqual(fired, 0)
  }

  func testARenameCompletingAfterAWorkspaceChangeChangesNothing() async {
    let (chats, cli, row) = await world()
    var fired = 0
    chats.onConversationRenamed = { _ in fired += 1 }
    cli.conversationRowResult = .success(ConversationRow(id: "s1", title: "Renamed in A"))
    cli.blockNext("renameConversation")
    async let renamed: Void = chats.rename(row, to: "Renamed in A", executable: executable)
    await cli.waitUntilBlocked("renameConversation")
    await switchWorkspace(chats, cli)
    cli.resume("renameConversation")
    await renamed

    assertBUntouched(chats)
    XCTAssertEqual(fired, 0)
  }

  /// A successful archive normally unpins the row locally and removes it
  /// from the active list; neither may happen to workspace B's rows.
  func testAnArchiveCompletingAfterAWorkspaceChangeIssuesNoFollowUp() async {
    let (chats, cli, row) = await world()
    var fired = 0
    chats.onConversationPinnedOrArchived = { _ in fired += 1 }
    cli.conversationRowResult = .success(ConversationRow(id: "s1", pinned: true, archived: true))
    cli.blockNext("setConversationArchived")
    async let archived: Void = chats.setArchived(row, on: true, executable: executable)
    await cli.waitUntilBlocked("setConversationArchived")
    await switchWorkspace(chats, cli)
    cli.resume("setConversationArchived")
    await archived

    assertBUntouched(chats)
    XCTAssertEqual(fired, 0)
    XCTAssertTrue(cli.pinCalls.isEmpty, "no unpin may be sent on workspace A's behalf")
  }

  func testADeleteCompletingAfterAWorkspaceChangeChangesNothing() async {
    let (chats, cli, row) = await world()
    var deleted: [String] = []
    chats.onConversationDeleted = { deleted.append($0) }
    cli.blockNext("deleteConversation")
    async let removed: Void = chats.delete(row, permanent: false, executable: executable)
    await cli.waitUntilBlocked("deleteConversation")
    await switchWorkspace(chats, cli)
    cli.resume("deleteConversation")
    await removed

    assertBUntouched(chats)
    XCTAssertEqual(deleted, [])
  }

  func testAFailedMutationAfterAWorkspaceChangeShowsNoError() async {
    let (chats, cli, row) = await world()
    cli.conversationRowResult = .failure(AgnesCLIError.invalidJSON("workspace A"))
    cli.blockNext("pinConversation")
    async let pinned: Void = chats.setPinned(row, on: true, executable: executable)
    await cli.waitUntilBlocked("pinConversation")
    await switchWorkspace(chats, cli)
    cli.resume("pinConversation")
    await pinned

    assertBUntouched(chats)
  }
}
