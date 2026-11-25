import Foundation

enum ReaderVerdict: Equatable {
  case proceed(ReaderNavigation)
  case confirm(ReaderNavigation)
  case check(ReaderNavigation, at: CGPoint)
}

struct ReaderLinkGate {
  static let touchLifetime: TimeInterval = 2
  static let menuLifetime: TimeInterval = 30

  private let now: () -> TimeInterval
  private var touchedAt: TimeInterval?
  private var touchedPoint = CGPoint.zero
  private var heldAt: TimeInterval?
  private(set) var confirming = false
  private var declined = false

  init(now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
    self.now = now
  }

  mutating func tapped(at point: CGPoint) {
    touchedAt = now()
    touchedPoint = point
    heldAt = nil
    declined = false
  }

  mutating func held() {
    heldAt = now()
    touchedAt = nil
    declined = false
  }

  mutating func reset() {
    touchedAt = nil
    heldAt = nil
    confirming = false
    declined = false
  }

  mutating func confirmationEnded(declined: Bool) {
    confirming = false
    self.declined = declined
  }

  mutating func decide(
    url: URL, mainFrame: Bool, linkActivated: Bool, assistive: Bool, policy: ReaderPolicy,
    routesInApp: (URL) -> Bool = { _ in false }
  ) -> ReaderVerdict {
    let navigation = policy.decide(
      ReaderNavigationRequest(url: url, mainFrame: mainFrame, userActivated: linkActivated))
    guard linkActivated else { return .proceed(navigation) }
    let touched = Self.take(&touchedAt, within: Self.touchLifetime, now: now())
    guard navigation.opens else { return .proceed(navigation) }
    if touched {
      guard case .openOutside(let target) = navigation, !routesInApp(target) else { return .proceed(navigation) }
      return .check(navigation, at: touchedPoint)
    }
    guard !confirming, !declined else { return .proceed(.cancel) }
    let fromMenu = Self.take(&heldAt, within: Self.menuLifetime, now: now())
    guard fromMenu || assistive else { return .proceed(.cancel) }
    confirming = true
    return .confirm(navigation)
  }

  mutating func resolve(_ navigation: ReaderNavigation, matchesTouchedLink: Bool) -> ReaderVerdict {
    if matchesTouchedLink { return .proceed(navigation) }
    guard !confirming, !declined else { return .proceed(.cancel) }
    confirming = true
    return .confirm(navigation)
  }

  static func matches(_ touchedLink: String?, destination: URL) -> Bool {
    touchedLink == destination.absoluteString
  }

  private static func take(_ stamp: inout TimeInterval?, within lifetime: TimeInterval, now: TimeInterval) -> Bool {
    defer { stamp = nil }
    return stamp.map { (0...lifetime).contains(now - $0) } ?? false
  }
}

struct ReaderTouchTracker {
  enum Outcome: Equatable {
    case tap
    case hold
    case none
  }

  static let slop: CGFloat = 10
  static let holdDuration: TimeInterval = 0.5

  private var start: (point: CGPoint, time: TimeInterval)?
  private var spoiled = false

  mutating func began(at point: CGPoint, time: TimeInterval, touches: Int) {
    if start != nil || touches != 1 { spoiled = true }
    if start == nil { start = (point, time) }
  }

  mutating func moved(to point: CGPoint) {
    guard let start else { return }
    if hypot(point.x - start.point.x, point.y - start.point.y) > Self.slop { spoiled = true }
  }

  mutating func ended(at point: CGPoint, time: TimeInterval, cancelled: Bool) -> Outcome {
    moved(to: point)
    guard !spoiled, let start else { return .none }
    if time - start.time >= Self.holdDuration { return .hold }
    return cancelled ? .none : .tap
  }

  mutating func reset() {
    start = nil
    spoiled = false
  }
}
