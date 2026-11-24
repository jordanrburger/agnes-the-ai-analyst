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
  private(set) var isOpen = false
  private(set) var path: [CommentRoute] = []
  private(set) var notice: String?
  private(set) var container: CommentsContainer = .sheet
  private(set) var sheetUp = false
  var status: CommentStatus = .open
  var model: ArtifactCommentsModel?
  var passages: PassageReader?
  var request: CommentsRequest?

  var showsSheet: Bool { isOpen && container == .sheet }
  var showsColumn: Bool { isOpen && container == .column && !sheetUp }
  var mayOpen: Bool { !isOpen || container == .column }

  func open(_ path: [CommentRoute] = [], notice: String? = nil) {
    guard mayOpen else { return }
    model?.flushDrafts()
    if !isOpen { status = .open }
    self.path = path
    self.notice = notice
    isOpen = true
  }

  func close() {
    guard isOpen else { return }
    model?.flushDrafts()
    isOpen = false
  }

  func move(to container: CommentsContainer) {
    guard self.container != container else { return }
    model?.flushDrafts()
    self.container = container
  }

  func documentReplaced() {
    model?.flushDrafts()
    if container == .sheet { close() }
    path = []
    notice = nil
    model = nil
  }

  func setPath(_ path: [CommentRoute], from container: CommentsContainer) {
    guard isOpen, self.container == container else { return }
    self.path = path
  }

  func sheetAppeared() { sheetUp = true }

  func sheetDismissed() { sheetUp = false }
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
