import Foundation
import XCTest

@testable import AgnesDesktop

/// A box resumed before its continuation is armed must still resolve. Before
/// the fix, an early `resume` found no continuation and was dropped, so the
/// continuation armed afterwards was never resumed and the awaiting task —
/// the shutdown escalation, in production — hung forever.
final class ResumeOnceBoxTests: XCTestCase {
  func testAResultDeliveredBeforeArmIsResumedTheMomentTheContinuationArrives() async {
    let box = ResumeOnceBox<Int>()
    box.resume(7)
    let resolved = expectation(description: "armed continuation resumes with the early value")
    Task {
      let value = await withCheckedContinuation { box.arm($0) }
      XCTAssertEqual(value, 7)
      resolved.fulfill()
    }
    await fulfillment(of: [resolved], timeout: 2)
  }

  func testOnlyTheFirstResultWinsWhetherItArrivesBeforeOrAfterArm() async {
    let box = ResumeOnceBox<Int>()
    box.resume(1)
    box.resume(2)
    let resolved = expectation(description: "the first early value wins")
    Task {
      let value = await withCheckedContinuation { box.arm($0) }
      box.resume(3)
      XCTAssertEqual(value, 1)
      resolved.fulfill()
    }
    await fulfillment(of: [resolved], timeout: 2)
  }

  func testCancellationLandingBeforeRegistrationStillResolvesTheWait() async {
    let resolved = expectation(description: "a pre-cancelled wait returns its cancellation value")
    Task {
      // Cancel this task before the wait starts: `withTaskCancellationHandler`
      // then runs `onCancel` synchronously, *before* `operation` has armed
      // the continuation — the exact ordering that used to lose the result.
      withUnsafeCurrentTask { $0?.cancel() }
      let value = await ResumeOnceBox<Int>.cancellable(whenCancelled: -1) { _ in
        // The real event never fires.
      }
      XCTAssertEqual(value, -1)
      resolved.fulfill()
    }
    await fulfillment(of: [resolved], timeout: 2)
  }
}
