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
}
