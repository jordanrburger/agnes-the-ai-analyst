import XCTest

final class TimeoutProbeTests: XCTestCase {
    func testHangsUntilTheAllowanceStopsIt() async throws {
        try await Task.sleep(nanoseconds: 3_600_000_000_000)
    }
}
