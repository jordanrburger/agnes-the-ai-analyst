import SwiftUI
import UIKit

private struct OfflineSwipe: ViewModifier {
  @Environment(AppModel.self) private var app
  @Environment(\.accessibilityReduceMotion) private var reduceMotion
  let artifactID: String
  let origin: String
  @State private var offset: CGFloat = 0
  @State private var started: OfflineAsk?
  @State private var accepts = 0

  func body(content: Content) -> some View {
    let saves = offersSave
    content
      .offset(x: offset)
      .background(alignment: .leading) { mark }
      .mask { Rectangle().padding(.leading, -OfflineSwipeArea.rowInset).padding(.vertical, -OfflineSwipeArea.rowInset) }
      .overlay {
        OfflineSwipeArea(id: artifactID, enabled: saves, onBegin: begin, onMove: move, onEnd: end)
          .accessibilityHidden(true)
      }
      .sensoryFeedback(.impact, trigger: past) { _, now in now }
      .sensoryFeedback(.success, trigger: accepts)
  }

  private var past: Bool { offset >= OfflineSwipeArea.threshold }

  private var offersSave: Bool {
    app.offline.copy(artifactID, origin: origin)?.manifest.kind != .manual
      && OfflineRowAction.available(artifactID, origin: origin, library: app.offline).contains(.save)
  }

  @ViewBuilder
  private var mark: some View {
    if offset > 0 {
      Image(systemName: past ? "arrow.down.circle.fill" : "arrow.down.circle")
        .font(.title2)
        .foregroundStyle(past ? Paper.action : Paper.textMuted)
        .opacity(min(1, offset / OfflineSwipeArea.threshold))
        .frame(width: offset)
        .accessibilityHidden(true)
    }
  }

  private func begin() { started = app.offline.ask(origin) }

  private func move(_ distance: CGFloat) {
    let over = max(0, distance - OfflineSwipeArea.threshold)
    offset = min(max(0, distance), OfflineSwipeArea.threshold) + over * 0.3
  }

  private func end(_ accepted: Bool) {
    let saves = accepted && started != nil && app.offline.ask(origin)?.opening == started?.opening && offersSave
    started = nil
    withAnimation(reduceMotion ? nil : .spring(duration: 0.3)) { offset = 0 }
    guard saves else { return }
    accepts += 1
    OfflineRowAction.save.perform(artifactID, origin: origin, library: app.offline)
  }
}

private struct OfflineSwipeArea: UIViewRepresentable {
  static let threshold: CGFloat = 88
  static let rowInset: CGFloat = 20
  static let edge: CGFloat = 24

  let id: String
  let enabled: Bool
  let onBegin: () -> Void
  let onMove: (CGFloat) -> Void
  let onEnd: (Bool) -> Void

  func makeCoordinator() -> Coordinator { Coordinator(area: self) }

  func makeUIView(context: Context) -> UIView {
    let view = UIView()
    view.isAccessibilityElement = false
    let pan = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.panned(_:)))
    pan.maximumNumberOfTouches = 1
    pan.delegate = context.coordinator
    view.addGestureRecognizer(pan)
    return view
  }

  func updateUIView(_ view: UIView, context: Context) {
    context.coordinator.area = self
    if !enabled { context.coordinator.finish(false) }
  }

  @MainActor
  final class Coordinator: NSObject, UIGestureRecognizerDelegate {
    var area: OfflineSwipeArea
    private var id: String?

    init(area: OfflineSwipeArea) { self.area = area }

    @objc func panned(_ pan: UIPanGestureRecognizer) {
      let distance = pan.translation(in: pan.view).x
      switch pan.state {
      case .began:
        guard area.enabled else { return }
        id = area.id
        area.onBegin()
        area.onMove(distance)
      case .changed:
        if id != nil { area.onMove(distance) }
      case .ended:
        finish(id == area.id && distance >= OfflineSwipeArea.threshold)
      case .cancelled, .failed:
        finish(false)
      default:
        break
      }
    }

    func finish(_ accepted: Bool) {
      guard id != nil else { return }
      id = nil
      area.onEnd(accepted)
    }

    func gestureRecognizerShouldBegin(_ recognizer: UIGestureRecognizer) -> Bool {
      guard let pan = recognizer as? UIPanGestureRecognizer, let view = pan.view, area.enabled || !leadsBack(view)
      else { return false }
      let moved = pan.translation(in: view)
      let start = pan.location(in: nil).x - moved.x
      return start >= OfflineSwipeArea.edge && moved.x > abs(moved.y)
    }

    func gestureRecognizer(
      _ recognizer: UIGestureRecognizer, shouldBeRequiredToFailBy other: UIGestureRecognizer
    ) -> Bool {
      area.enabled && other is UIPanGestureRecognizer && !(other is UIScreenEdgePanGestureRecognizer)
        && !(other.view is UIScrollView)
    }

    private func leadsBack(_ view: UIView) -> Bool {
      var responder: UIResponder? = view
      while let current = responder {
        if let navigation = current as? UINavigationController { return navigation.viewControllers.count > 1 }
        responder = current.next
      }
      return false
    }
  }
}

extension View {
  @ViewBuilder
  func offlineSwipe(_ artifactID: String, origin: String?) -> some View {
    if let origin {
      modifier(OfflineSwipe(artifactID: artifactID, origin: origin))
    } else {
      self
    }
  }
}
