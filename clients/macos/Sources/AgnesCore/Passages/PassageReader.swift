import Foundation
import Observation

public enum PassageCapture: Equatable, Sendable {
  case passage(PassageSelection)
  case text(String)
}

public enum PassageSearchFailure: Error, Equatable {
  case missing
  case ambiguous
  case unreadable
}

@MainActor
@Observable
public final class PassageReader {
  public private(set) var hasSelection = false
  public private(set) var generation = 0
  public private(set) var places: [String: PassagePlace] = [:]
  @ObservationIgnored private weak var script: (any PassageScripting)?
  @ObservationIgnored private var token = 0
  @ObservationIgnored private var selectionCheck = 0
  @ObservationIgnored private var painted = false
  @ObservationIgnored private var marks: [PassageMark] = []
  @ObservationIgnored private var marked: (token: Int, ids: [String], lengths: [Int])?
  @ObservationIgnored private let markDelays: [Duration]

  public init(markDelays: [Duration] = [.zero, .seconds(1), .seconds(3)]) {
    self.markDelays = markDelays
  }

  public func attach(_ script: any PassageScripting) { self.script = script }

  public func documentChanged() {
    generation += 1
    painted = false
    hasSelection = false
    places = [:]
    marks = []
    marked = nil
  }

  public func selectionChanged(from sender: any PassageScripting) async {
    guard sender === script else { return }
    selectionCheck += 1
    let check = selectionCheck
    let generation = generation
    let confirmed = PassageValue.bool(await sender.call(PassageScript.selecting, [:])) == true
    guard check == selectionCheck, generation == self.generation, hasSelection != confirmed else { return }
    hasSelection = confirmed
  }

  public func deselect(_ anchor: PassageAnchor?) async {
    let generation = generation
    if let anchor {
      guard case .passage(let selection) = await capture(), selection.anchor == anchor else { return }
    }
    guard generation == self.generation, let script else { return }
    _ = await script.call(PassageScript.deselect, [:])
    guard generation == self.generation else { return }
    selectionCheck += 1
    hasSelection = false
  }

  public func capture() async -> PassageCapture? {
    guard let (snapshot, _) = await read() else { return nil }
    let generation = generation
    let marks = marks.filter { $0.open && !$0.isWaiting }
    let captured = await Task.detached { () -> PassageCapture? in
      if snapshot.over { return PassageText.quote(snapshot.selected).map(PassageCapture.text) }
      let text = PassageText(snapshot.text)
      return text.quoted(start: snapshot.start, end: snapshot.end, selected: snapshot.selected).map {
        .passage(Self.selection($0.anchor, at: $0.range, marks: marks, in: text))
      }
    }.value
    return generation == self.generation ? captured : nil
  }

  public func find(_ phrase: String) async -> Result<PassageSelection, PassageSearchFailure> {
    guard let script, let (snapshot, token) = await read(.find), !snapshot.over else { return .failure(.unreadable) }
    let generation = generation
    let marks = marks.filter { $0.open && !$0.isWaiting }
    let (text, tiers) = await Task.detached {
      let text = PassageText(snapshot.text)
      return (text, text.matches(String(phrase.prefix(PassageLimits.exact))))
    }.value
    let bounded = Array(Set(tiers.filter { $0.count <= PassageLimits.phraseMatches }.joined()))
    var visible: Set<Range<Int>> = []
    if !bounded.isEmpty {
      guard generation == self.generation else { return .failure(.unreadable) }
      let answer = await script.call(
        PassageScript.visible, ["token": token, "offsets": bounded.flatMap { [$0.lowerBound, $0.upperBound] }])
      guard answer is [Any] else { return .failure(.unreadable) }
      visible = Set(PassageValue.indexes(answer, below: bounded.count).map { bounded[$0] })
    }
    let outcome = await Task.detached { () -> Result<PassageSelection, PassageSearchFailure> in
      switch PassageText.choose(tiers, visible: visible) {
      case .missing: return .failure(.missing)
      case .ambiguous: return .failure(.ambiguous)
      case .found(let range):
        guard let quoted = text.quoted(range) else { return .failure(.missing) }
        return .success(Self.selection(quoted.anchor, at: quoted.range, marks: marks, in: text))
      }
    }.value
    return generation == self.generation ? outcome : .failure(.unreadable)
  }

  public func mark(_ wanted: [PassageMark]) async {
    let generation = generation
    let bounded = Array(wanted.prefix(PassageLimits.marks))
    marks = bounded
    marked = nil
    if bounded.isEmpty {
      places = [:]
      guard painted, let script else { return }
      painted = false
      _ = await script.call(PassageScript.clear, [:])
      return
    }
    for delay in markDelays {
      if delay > .zero { try? await Task.sleep(for: delay) }
      guard !Task.isCancelled, generation == self.generation else { return }
      if await place(bounded, generation: generation), bounded.allSatisfy({ places[$0.id]?.range != nil }) { return }
    }
  }

  public func locate(_ anchor: PassageAnchor) async -> PassagePlace? {
    let generation = generation
    guard let (snapshot, _) = await read(), !snapshot.over else { return nil }
    let place = await Task.detached { PassageText(snapshot.text).locate(anchor) }.value
    return generation == self.generation ? place : nil
  }

  public func reveal(_ id: String, anchor: PassageAnchor? = nil) async -> Bool {
    let generation = generation
    guard let anchor = anchor ?? marks.first(where: { $0.id == id })?.anchor,
      let (snapshot, token) = await read(.reveal), !snapshot.over
    else { return false }
    let place = await Task.detached { PassageText(snapshot.text).locate(anchor) }.value
    guard generation == self.generation else { return false }
    places[id] = place
    guard let range = place.range, let script else { return false }
    let shown = await script.call(
      PassageScript.reveal, ["token": token, "start": range.lowerBound, "end": range.upperBound])
    return generation == self.generation && PassageValue.bool(shown) == true
  }

  public func thread(at point: CGPoint) async -> String? {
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
    guard let (snapshot, token) = await read(.mark), !snapshot.over, let script else { return false }
    let found = await Task.detached { () -> [String: PassagePlace] in
      let text = PassageText(snapshot.text)
      return Dictionary(wanted.map { ($0.id, text.locate($0.anchor)) }, uniquingKeysWith: { first, _ in first })
    }.value
    guard !Task.isCancelled, generation == self.generation else { return false }
    let waiting = wanted.filter(\.isWaiting)
    var waitingCount = 0
    var ids: [String] = []
    var ranges: [Range<Int>] = []
    for mark in waiting + wanted.filter({ !$0.isWaiting && $0.open }) {
      guard let range = found[mark.id]?.range else { continue }
      ids.append(mark.id)
      ranges.append(range)
      if mark.isWaiting { waitingCount += 1 }
    }
    if !ranges.isEmpty { painted = true }
    let answer = await script.call(
      PassageScript.mark,
      ["token": token, "offsets": ranges.flatMap { [$0.lowerBound, $0.upperBound] }, "waiting": waitingCount])
    guard !Task.isCancelled, generation == self.generation else { return false }
    guard PassageValue.bool(answer) == true else {
      marked = nil
      return false
    }
    marked = (token, ids, ranges.map(\.count))
    if places != found { places = found }
    return true
  }

  private enum Purpose: Int {
    case capture
    case mark
    case reveal
    case find
  }

  private func read(_ purpose: Purpose = .capture) async -> (PassageSnapshot, Int)? {
    guard let script else { return nil }
    let generation = generation
    token += 1
    let token = token
    let answer = await script.call(PassageScript.read, ["token": token, "slot": purpose.rawValue])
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
