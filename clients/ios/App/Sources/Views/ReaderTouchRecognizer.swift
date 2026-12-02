import GameController
import UIKit

final class ReaderTouchRecognizer: UIGestureRecognizer, UIGestureRecognizerDelegate {
  var onTouch: (ReaderTouchTracker.Outcome, UITouch) -> Void = { _, _ in }
  private var tracker = ReaderTouchTracker()

  init() {
    super.init(target: nil, action: nil)
    cancelsTouchesInView = false
    delaysTouchesBegan = false
    delaysTouchesEnded = false
    delegate = self
  }

  override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
    guard let touch = touches.first else { return }
    tracker.began(at: touch.location(in: nil), time: touch.timestamp, touches: touches.count)
  }

  override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) {
    for touch in touches { tracker.moved(to: touch.location(in: nil)) }
  }

  override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
    finish(touches, cancelled: false)
  }

  override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
    finish(touches, cancelled: true)
  }

  override func reset() {
    super.reset()
    tracker.reset()
  }

  override func canPrevent(_ preventedGestureRecognizer: UIGestureRecognizer) -> Bool { false }

  override func canBePrevented(by preventingGestureRecognizer: UIGestureRecognizer) -> Bool { false }

  func gestureRecognizer(
    _ gestureRecognizer: UIGestureRecognizer,
    shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer
  ) -> Bool { true }

  private func finish(_ touches: Set<UITouch>, cancelled: Bool) {
    guard let touch = touches.first else { return }
    let outcome = tracker.ended(at: touch.location(in: nil), time: touch.timestamp, cancelled: cancelled)
    state = .failed
    onTouch(outcome, touch)
  }
}

@MainActor
enum ReaderAssistance {
  static var active: Bool {
    UIAccessibility.isVoiceOverRunning || UIAccessibility.isSwitchControlRunning || GCKeyboard.coalesced != nil
  }
}
