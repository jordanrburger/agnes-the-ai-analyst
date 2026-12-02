import SwiftUI
import UIKit

struct BarAnchor: UIViewControllerRepresentable {
  let turn: Int

  func makeUIViewController(context: Context) -> BarAnchorController { BarAnchorController(turn: turn) }

  func updateUIViewController(_ controller: BarAnchorController, context: Context) { controller.turned(to: turn) }
}

final class BarAnchorController: UIViewController {
  static let settle: Duration = .milliseconds(400)

  private var turn: Int
  private var pending: Task<Void, Never>?
  private var waits = false

  init(turn: Int) {
    self.turn = turn
    super.init(nibName: nil, bundle: nil)
  }

  required init?(coder: NSCoder) { nil }

  override func viewDidAppear(_ animated: Bool) {
    super.viewDidAppear(animated)
    if waits { rebuild() }
  }

  func turned(to next: Int) {
    guard next != turn else { return }
    turn = next
    waits = true
    pending?.cancel()
    pending = Task { [weak self] in
      await Task.yield()
      self?.rebuild()
      try? await Task.sleep(for: Self.settle)
      guard !Task.isCancelled else { return }
      self?.rebuild()
    }
  }

  private func rebuild() {
    guard view.window != nil, let navigation = navigationController, let screen = navigation.topViewController,
      navigation.transitionCoordinator == nil, holds(screen), !navigation.isNavigationBarHidden
    else { return }
    waits = false
    BarRepair.rebuild(navigation, screen: screen)
  }

  private func holds(_ screen: UIViewController) -> Bool {
    var parent: UIViewController? = self
    while let current = parent, current !== screen { parent = current.parent }
    return parent != nil
  }
}

@MainActor
enum BarRepair {
  static func rebuild(_ navigation: UINavigationController, screen: UIViewController) {
    let item = screen.navigationItem
    let (leading, center, trailing) = (item.leadingItemGroups, item.centerItemGroups, item.trailingItemGroups)
    item.leadingItemGroups = []
    item.centerItemGroups = []
    item.trailingItemGroups = []
    navigation.setNavigationBarHidden(true, animated: false)
    navigation.setNavigationBarHidden(false, animated: false)
    item.leadingItemGroups = leading
    item.centerItemGroups = center
    item.trailingItemGroups = trailing
    navigation.navigationBar.setNeedsLayout()
  }
}
