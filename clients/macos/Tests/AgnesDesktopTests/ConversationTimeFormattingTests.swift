import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

/// Pins `ConversationTimeFormatting` against `datetime.js`'s exact
/// thresholds (chats_page.js:667-671's rationale: "on a conversation list
/// recency is the question"), using a fixed `now` rather than the wall
/// clock.
final class ConversationTimeFormattingTests: XCTestCase {
  private let now = ISO8601DateFormatter().date(from: "2026-09-15T12:00:00Z")!

  private func iso(secondsBeforeNow seconds: TimeInterval) -> String {
    ISO8601DateFormatter().string(from: now.addingTimeInterval(-seconds))
  }

  func testUnparseableStampReturnsNil() {
    XCTAssertNil(ConversationTimeFormatting.relative(from: "not-a-date", now: now))
    XCTAssertNil(ConversationTimeFormatting.absolute(from: "not-a-date"))
  }

  func testJustNowBelow45Seconds() {
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 0), now: now),
      Vocabulary.commonTimeJustNow)
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 44), now: now),
      Vocabulary.commonTimeJustNow)
  }

  func testOneMinuteBoundary() {
    // 45s-89s both read "1m ago" (datetime.js:58).
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 45), now: now),
      Vocabulary.commonTimeMinutesAgo(minutes: 1))
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 89), now: now),
      Vocabulary.commonTimeMinutesAgo(minutes: 1))
  }

  func testMinutesAgo() {
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 5 * 60), now: now),
      Vocabulary.commonTimeMinutesAgo(minutes: 5))
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 44 * 60), now: now),
      Vocabulary.commonTimeMinutesAgo(minutes: 44))
  }

  func testOneHourBoundary() {
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 45 * 60), now: now),
      Vocabulary.commonTimeHoursAgo(hours: 1))
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 89 * 60), now: now),
      Vocabulary.commonTimeHoursAgo(hours: 1))
  }

  func testHoursAgo() {
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 5 * 3600), now: now),
      Vocabulary.commonTimeHoursAgo(hours: 5))
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 23 * 3600), now: now),
      Vocabulary.commonTimeHoursAgo(hours: 23))
  }

  func testDaysAgo() {
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 2 * 86400), now: now),
      Vocabulary.commonTimeDaysAgo(days: 2))
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: iso(secondsBeforeNow: 6 * 86400), now: now),
      Vocabulary.commonTimeDaysAgo(days: 6))
  }

  /// 7 days or older falls back to the calendar date (`datetime.js:66`),
  /// never an ever-growing "N days ago".
  func testSevenDaysOrOlderFallsBackToTheCalendarDate() {
    let stamp = iso(secondsBeforeNow: 10 * 86400)
    // The fallback is the plain calendar date, not a time-of-day stamp —
    // assert against a fixed time zone so the test is deterministic.
    XCTAssertEqual(
      ConversationTimeFormatting.relative(from: stamp, now: now, timeZone: TimeZone(identifier: "UTC")!),
      dateOnly(stamp, timeZone: TimeZone(identifier: "UTC")!))
  }

  func testAbsoluteFormatsAsLocalDateAndTime() {
    let stamp = "2026-08-05T21:58:12.314159+00:00"
    XCTAssertEqual(
      ConversationTimeFormatting.absolute(from: stamp, timeZone: TimeZone(identifier: "UTC")!),
      "2026-08-05 21:58")
  }

  /// Python's `isoformat()` microseconds (6 digits) must not fail to parse.
  func testMicrosecondPrecisionStampParses() {
    let stamp = "2026-08-05T21:58:12.314159+00:00"
    XCTAssertNotNil(ConversationTimeFormatting.absolute(from: stamp))
  }

  private func dateOnly(_ iso: String, timeZone: TimeZone) -> String? {
    guard let date = ISO8601DateFormatter().date(from: iso) else { return nil }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = timeZone
    formatter.dateFormat = "yyyy-MM-dd"
    return formatter.string(from: date)
  }
}
