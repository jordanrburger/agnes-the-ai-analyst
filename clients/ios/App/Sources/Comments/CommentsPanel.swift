import Foundation
import Observation

enum CommentsContainer: Equatable {
  case sheet
  case column
}

enum CommentsRequest: Equatable {
  case show(String)
  case link(URL)
  case done
}

@MainActor
@Observable
final class CommentsPanel {
  private enum Sheet {
    case gone
    case requested
    case up
  }

  private(set) var isOpen = false
  private(set) var path: [CommentRoute] = []
  private(set) var notice: String?
  private(set) var container: CommentsContainer = .sheet
  private(set) var turn = 0
  var status: CommentStatus = .open
  var model: ArtifactCommentsModel?
  var passages: PassageReader?
  var request: CommentsRequest?
  private var sheet: Sheet = .gone
  @ObservationIgnored private var settling: Task<Void, Never>?
  @ObservationIgnored private let sheetGrace: Duration

  init(sheetGrace: Duration = .seconds(1)) {
    self.sheetGrace = sheetGrace
  }

  var showsSheet: Bool { isOpen && container == .sheet }
  var showsColumn: Bool { isOpen && container == .column && sheet == .gone }
  var mayOpen: Bool { !isOpen || container == .column }

  func open(_ path: [CommentRoute] = [], notice: String? = nil) {
    guard mayOpen else { return }
    model?.flushDrafts()
    if !isOpen { status = .open }
    self.notice = notice
    isOpen = true
    go(to: path)
    sheetChanged()
  }

  func close() {
    guard isOpen else { return }
    model?.flushDrafts()
    model?.asking = nil
    isOpen = false
    turn += 1
    sheetChanged()
  }

  func move(to container: CommentsContainer) {
    guard self.container != container else { return }
    model?.flushDrafts()
    self.container = container
    sheetChanged()
  }

  func documentReplaced() {
    model?.flushDrafts()
    if container == .sheet { close() }
    go(to: [])
    notice = nil
    status = .open
    model = nil
  }

  func setPath(_ path: [CommentRoute], from container: CommentsContainer) {
    guard isOpen, self.container == container, self.path != path else { return }
    go(to: path)
  }

  func found(_ selection: PassageSelection, turn: Int) {
    guard isOpen, self.turn == turn else { return }
    go(to: [.passage(selection)])
  }

  func sent(_ anchor: PassageAnchor?) {
    guard isOpen else { return }
    switch path.last {
    case .compose where anchor == nil: break
    case .passage(let selection) where selection.anchor == anchor: break
    default: return
    }
    status = .open
    go(to: [])
  }

  func sheetAppeared() {
    settling?.cancel()
    sheet = .up
  }

  func sheetDismissed() {
    sheet = showsSheet ? .requested : .gone
  }

  private func go(to path: [CommentRoute]) {
    if path.last != self.path.last { model?.asking = nil }
    self.path = path
    turn += 1
  }

  private func sheetChanged() {
    settling?.cancel()
    if showsSheet {
      if sheet == .gone { sheet = .requested }
      return
    }
    guard sheet == .requested else { return }
    settling = Task { [weak self, sheetGrace] in
      try? await Task.sleep(for: sheetGrace)
      guard let self, !Task.isCancelled, self.sheet == .requested, !self.showsSheet else { return }
      self.sheet = .gone
    }
  }
}

@MainActor
@Observable
final class CommentsColumn {
  private struct Place: Equatable {
    let depth: Int
    let route: ScreenRoute?
  }

  private var panel: CommentsPanel?
  @ObservationIgnored private var place = Place(depth: 0, route: nil)

  var shown: CommentsPanel? { panel?.showsColumn == true ? panel : nil }

  func pathChanged(_ path: [ScreenRoute]) {
    let next = Place(depth: path.count, route: path.last)
    guard next != place else { return }
    place = next
    panel?.close()
    panel = nil
  }

  func claim(_ panel: CommentsPanel, route: ArtifactRoute) {
    guard place.route == .artifact(route) else {
      panel.close()
      return
    }
    if self.panel !== panel { self.panel?.close() }
    self.panel = panel
  }
}
