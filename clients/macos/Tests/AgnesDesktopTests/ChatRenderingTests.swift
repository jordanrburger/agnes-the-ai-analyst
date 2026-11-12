import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatRenderingTests: XCTestCase {

  func testTheMarkdownCacheParsesOncePerMessageRevision() async {
    let cache = ChatMarkdownCache()

    _ = await cache.blocks(id: "m1", revision: 1, text: "# Title")
    _ = await cache.blocks(id: "m1", revision: 1, text: "# Title")
    var count = await cache.parseCount()
    XCTAssertEqual(count, 1, "a repeat request at the same revision must hit the cache")

    let updated = await cache.blocks(id: "m1", revision: 2, text: "# Title\n\nBody")
    count = await cache.parseCount()
    XCTAssertEqual(count, 2)
    XCTAssertEqual(updated.count, 2)
  }

  func testTheCacheKeepsMessagesApart() async {
    let cache = ChatMarkdownCache()
    let first = await cache.blocks(id: "m1", revision: 1, text: "# One")
    let second = await cache.blocks(id: "m2", revision: 1, text: "# Two")
    XCTAssertNotEqual(first, second)
    let count = await cache.parseCount()
    XCTAssertEqual(count, 2)
  }

  /// `ChatView` used to hold `private let cache = ChatMarkdownCache()` — a
  /// stored property re-initialized every time the value-type `View` is
  /// constructed, which SwiftUI does on every body re-evaluation of the
  /// parent. Two `ChatView`s built over the same model must resolve to the
  /// identical cache actor, not two fresh ones, or the cap and `retainOnly`
  /// eviction Task 7 introduced are dead code.
  @MainActor
  func testTwoChatViewsOverTheSameModelShareOneMarkdownCache() {
    let model = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    let app = AppModel(cli: ChatTestCLI())
    let account = AccountModel(cli: ChatTestCLI())
    let dashboard = ChatDashboardModel(cli: ChatTestCLI())
    let first = ChatView(
      model: model, app: app, account: account, dashboard: dashboard,
      agentConversations: AgentConversationsModel(cli: ChatTestCLI())
    ).cache
    let second = ChatView(
      model: model, app: app, account: account, dashboard: dashboard,
      agentConversations: AgentConversationsModel(cli: ChatTestCLI())
    ).cache

    XCTAssertTrue(first === second, "every ChatView over one model must share one markdown cache")
    XCTAssertTrue(first === model.markdownCache)
  }

  func testALargeStreamingMessageRendersAsPlainTextUntilItCloses() {
    let big = ChatRenderPolicy.plainTextThresholdBytes + 1
    XCTAssertTrue(ChatRenderPolicy.rendersAsPlainText(isStreaming: true, byteCount: big))
    XCTAssertFalse(ChatRenderPolicy.rendersAsPlainText(isStreaming: false, byteCount: big))
    XCTAssertFalse(ChatRenderPolicy.rendersAsPlainText(isStreaming: true, byteCount: 1_024))
  }

  func testSnapshotsArePublishedAtMostThirtyTimesASecond() {
    var throttle = TranscriptPublishThrottle()
    let start = Date()
    XCTAssertTrue(throttle.shouldPublish(now: start))
    XCTAssertFalse(throttle.shouldPublish(now: start.addingTimeInterval(0.01)))
    XCTAssertTrue(throttle.shouldPublish(now: start.addingTimeInterval(0.04)))
  }

  // MARK: A publish outside `shouldPublish` must still count

  func testMarkPublishedResetsTheWindowSoTheVeryNextDeltaDoesNotAlsoPublish() {
    var throttle = TranscriptPublishThrottle()
    let start = Date()
    XCTAssertTrue(throttle.shouldPublish(now: start))

    // A timer-driven flush publishes without going through `shouldPublish` —
    // without recording it, the throttle's notion of "last publish" goes
    // stale and the very next delta publishes again immediately.
    let timerFlushedAt = start.addingTimeInterval(0.033)
    throttle.markPublished(now: timerFlushedAt)

    XCTAssertFalse(
      throttle.shouldPublish(now: timerFlushedAt.addingTimeInterval(0.001)),
      "a delta right after a recorded publish must wait for the next window")
  }

  // MARK: The Markdown cache is bounded

  func testTheCacheEvictsTheOldestEntryOnceTheCapIsReached() async {
    let cache = ChatMarkdownCache()
    for index in 0..<ChatMarkdownCache.maxEntries {
      _ = await cache.blocks(id: "m\(index)", revision: 1, text: "# \(index)")
    }
    let countAtCap = await cache.entryCount()
    XCTAssertEqual(countAtCap, ChatMarkdownCache.maxEntries)
    let parsesAtCap = await cache.parseCount()

    // One more distinct id pushes the cap and must evict "m0".
    _ = await cache.blocks(
      id: "mOverflow", revision: 1, text: "# overflow")
    let countAfterOverflow = await cache.entryCount()
    XCTAssertEqual(countAfterOverflow, ChatMarkdownCache.maxEntries, "the cap must not grow")

    _ = await cache.blocks(id: "m0", revision: 1, text: "# 0")
    let parsesAfterRequery = await cache.parseCount()
    XCTAssertEqual(
      parsesAfterRequery, parsesAtCap + 2,
      "the evicted entry must re-parse, proving it was actually dropped")
  }

  func testRetainOnlyEvictsEntriesNotInTheVisibleConversation() async {
    let cache = ChatMarkdownCache()
    _ = await cache.blocks(id: "m1", revision: 1, text: "# One")
    _ = await cache.blocks(id: "m2", revision: 1, text: "# Two")
    let parsesBeforeSwitch = await cache.parseCount()

    // A conversation switch: only "m2" is still on screen.
    await cache.retainOnly(["m2"])
    let countAfterRetain = await cache.entryCount()
    XCTAssertEqual(countAfterRetain, 1)

    _ = await cache.blocks(id: "m2", revision: 1, text: "# Two")
    let parsesAfterVisibleRequery = await cache.parseCount()
    XCTAssertEqual(
      parsesAfterVisibleRequery, parsesBeforeSwitch,
      "the still-visible entry must still hit the cache")

    _ = await cache.blocks(id: "m1", revision: 1, text: "# One")
    let parsesAfterDroppedRequery = await cache.parseCount()
    XCTAssertEqual(
      parsesAfterDroppedRequery, parsesBeforeSwitch + 1,
      "the entry dropped by retainOnly must re-parse")
  }
}
