import Foundation
import Observation

enum PassageCapture: Equatable, Sendable {
  case passage(PassageSelection)
  case text(String)
}

enum PassageSearchFailure: Error, Equatable {
  case missing
  case ambiguous
  case unreadable
}

@MainActor
@Observable
final class PassageReader {
  private(set) var hasSelection = false
  private(set) var generation = 0
  private(set) var places: [String: PassagePlace] = [:]
  @ObservationIgnored private weak var script: (any PassageScripting)?
  @ObservationIgnored private var token = 0
  @ObservationIgnored private var marks: [PassageMark] = []
  @ObservationIgnored private var marked: (token: Int, ids: [String], lengths: [Int])?
  @ObservationIgnored private let markDelays: [Duration]

  init(markDelays: [Duration] = [.zero, .seconds(1), .seconds(3)]) {
    self.markDelays = markDelays
  }

  func attach(_ script: any PassageScripting) { self.script = script }

  func documentChanged() {
    generation += 1
    hasSelection = false
    places = [:]
    marks = []
    marked = nil
  }

  func selectionChanged(_ selected: Bool, from sender: any PassageScripting) {
    guard sender === script, hasSelection != selected else { return }
    hasSelection = selected
  }

  func capture() async -> PassageCapture? {
    guard let (snapshot, _) = await read() else { return nil }
    let generation = generation
    let marks = marks.filter(\.open)
    let captured = await Task.detached { () -> PassageCapture? in
      if snapshot.over { return PassageText.quote(snapshot.selected).map(PassageCapture.text) }
      let text = PassageText(snapshot.text)
      guard let anchor = text.anchor(start: snapshot.start, end: snapshot.end, selected: snapshot.selected) else {
        return nil
      }
      let exact = snapshot.start >= 0 && snapshot.end > snapshot.start ? snapshot.start..<snapshot.end : nil
      return .passage(Self.selection(anchor, at: exact ?? text.locate(anchor).range, marks: marks, in: text))
    }.value
    return generation == self.generation ? captured : nil
  }

  func find(_ phrase: String) async -> Result<PassageSelection, PassageSearchFailure> {
    guard let (snapshot, _) = await read(), !snapshot.over else { return .failure(.unreadable) }
    let generation = generation
    let marks = marks.filter(\.open)
    let outcome = await Task.detached { () -> Result<PassageSelection, PassageSearchFailure> in
      let text = PassageText(snapshot.text)
      switch text.find(String(phrase.prefix(PassageLimits.exact))) {
      case .missing: return .failure(.missing)
      case .ambiguous: return .failure(.ambiguous)
      case .found(let range):
        guard let anchor = text.anchor(range) else { return .failure(.missing) }
        return .success(Self.selection(anchor, at: range, marks: marks, in: text))
      }
    }.value
    return generation == self.generation ? outcome : .failure(.unreadable)
  }

  func mark(_ wanted: [PassageMark]) async {
    let generation = generation
    let bounded = Array(wanted.prefix(PassageLimits.marks))
    marks = bounded
    marked = nil
    for delay in markDelays {
      if delay > .zero { try? await Task.sleep(for: delay) }
      guard !Task.isCancelled, generation == self.generation else { return }
      if await place(bounded, generation: generation), bounded.allSatisfy({ places[$0.id]?.range != nil }) { return }
    }
  }

  func reveal(_ id: String) async -> Bool {
    let generation = generation
    guard let anchor = marks.first(where: { $0.id == id })?.anchor, let (snapshot, token) = await read(),
      !snapshot.over
    else { return false }
    let place = await Task.detached { PassageText(snapshot.text).locate(anchor) }.value
    guard generation == self.generation else { return false }
    places[id] = place
    guard let range = place.range, let script else { return false }
    let shown = await script.call(
      PassageScript.reveal, ["token": token, "start": range.lowerBound, "end": range.upperBound])
    return generation == self.generation && PassageValue.bool(shown) == true
  }

  func thread(at point: CGPoint) async -> String? {
    guard !hasSelection, let marked, !marked.ids.isEmpty, let script, point.x.isFinite, point.y.isFinite
    else { return nil }
    let generation = generation
    let answer = await script.call(
      PassageScript.hit, ["token": marked.token, "pageX": Double(point.x), "pageY": Double(point.y)])
    guard generation == self.generation, self.marked?.token == marked.token else { return nil }
    let hits = PassageValue.indexes(answer, below: marked.ids.count)
    return hits.min { marked.lengths[$0] < marked.lengths[$1] }.map { marked.ids[$0] }
  }

  private func place(_ wanted: [PassageMark], generation: Int) async -> Bool {
    guard let (snapshot, token) = await read(), !snapshot.over, let script else { return false }
    let found = await Task.detached { () -> [String: PassagePlace] in
      let text = PassageText(snapshot.text)
      return Dictionary(wanted.map { ($0.id, text.locate($0.anchor)) }, uniquingKeysWith: { first, _ in first })
    }.value
    guard !Task.isCancelled, generation == self.generation else { return false }
    var ids: [String] = []
    var ranges: [Range<Int>] = []
    for mark in wanted where mark.open {
      guard let range = found[mark.id]?.range else { continue }
      ids.append(mark.id)
      ranges.append(range)
    }
    let answer = await script.call(
      PassageScript.mark, ["token": token, "offsets": ranges.flatMap { [$0.lowerBound, $0.upperBound] }])
    guard !Task.isCancelled, generation == self.generation else { return false }
    guard PassageValue.bool(answer) == true else {
      marked = nil
      return false
    }
    marked = (token, ids, ranges.map(\.count))
    if places != found { places = found }
    return true
  }

  private func read() async -> (PassageSnapshot, Int)? {
    guard let script else { return nil }
    let generation = generation
    token += 1
    let token = token
    let answer = await script.call(PassageScript.read, ["token": token])
    guard generation == self.generation, let snapshot = PassageSnapshot.decode(answer) else { return nil }
    return (snapshot, token)
  }

  private nonisolated static func selection(
    _ anchor: PassageAnchor, at range: Range<Int>?, marks: [PassageMark], in text: PassageText
  ) -> PassageSelection {
    guard let range else { return PassageSelection(anchor: anchor) }
    return PassageSelection(
      anchor: anchor, threadIDs: marks.filter { text.locate($0.anchor).range?.overlaps(range) == true }.map(\.id))
  }
}
