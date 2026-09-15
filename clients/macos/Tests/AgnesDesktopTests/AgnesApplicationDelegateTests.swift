import Foundation
import XCTest

@testable import AgnesDesktop

/// Round 1, Minor 7: `applicationShouldTerminate`'s two branches — no
/// coordinator yet (`.terminateNow`) and a coordinator present
/// (`.terminateLater`, deferring to `replySink`) — were previously
/// untestable because `NSApplication.shared.reply` is hard-wired. The
/// delegate's `replySink` seam makes both observable without touching
/// `NSApplication`.
@MainActor
final class AgnesApplicationDelegateTests: XCTestCase {
  func testTerminateNowWhenNoCoordinatorHasBeenAssignedYet() {
    let delegate = AgnesApplicationDelegate()
    var repliedWith: [Bool] = []
    delegate.replySink = { repliedWith.append($0) }

    let reply = delegate.applicationShouldTerminate(NSApplication.shared)

    XCTAssertEqual(reply, .terminateNow)
    XCTAssertTrue(repliedWith.isEmpty, "no coordinator means no deferred reply is ever sent")
  }

  func testTerminateLaterDefersToTheCoordinatorAndItsReplyReachesReplySink() async {
    let delegate = AgnesApplicationDelegate()
    let coordinator = TerminationCoordinator(
      chat: ChatModel(
        runnerFactory: { FakeChatSessionRunner() },
        cli: ChatTestCLI(),
        executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) }),
      runs: AppModel(cli: ChatTestCLI()))
    delegate.coordinator = coordinator
    var repliedWith: [Bool] = []
    delegate.replySink = { repliedWith.append($0) }

    let reply = delegate.applicationShouldTerminate(NSApplication.shared)
    XCTAssertEqual(reply, .terminateLater)

    let deadline = Date().addingTimeInterval(3)
    while repliedWith.isEmpty, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    XCTAssertEqual(repliedWith, [true])
  }
}
