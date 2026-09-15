import Foundation
import XCTest

/// Condition-based wait. The sleep is a poll interval inside a bounded
/// deadline loop, never a fixed "wait long enough" delay.
@MainActor
func waitUntil(
  _ condition: @MainActor () -> Bool,
  timeout: TimeInterval = 2,
  _ message: String = "condition never became true",
  file: StaticString = #filePath,
  line: UInt = #line
) async {
  let pollInterval: UInt64 = 1_000_000  // 1 ms
  let deadline = Date().addingTimeInterval(timeout)
  while !condition() {
    if Date() > deadline {
      return XCTFail("\(message) within \(timeout)s", file: file, line: line)
    }
    try? await Task.sleep(nanoseconds: pollInterval)
  }
}
