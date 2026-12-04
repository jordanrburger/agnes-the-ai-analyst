import Foundation

enum DictationUpdate: Equatable, Sendable {
  case partial(String)
  case final(String)
}

struct DictationInsertion: Equatable {
  private(set) var pending = ""

  func tracks(_ text: String) -> Bool {
    pending.isEmpty || text.hasSuffix(pending)
  }

  mutating func apply(_ update: DictationUpdate, to text: String) -> String? {
    guard tracks(text) else { return nil }
    var base = text
    if !pending.isEmpty {
      base.removeLast(pending.count)
    }
    let segment: String
    let isFinal: Bool
    switch update {
    case .partial(let value):
      segment = value
      isFinal = false
    case .final(let value):
      segment = value
      isFinal = true
    }
    let trimmed = segment.trimmingCharacters(in: .whitespacesAndNewlines)
    let piece = trimmed.isEmpty ? "" : Self.separator(after: base, before: trimmed) + trimmed
    pending = isFinal ? "" : piece
    return base + piece
  }

  mutating func commit() {
    pending = ""
  }

  static func separator(after base: String, before next: String) -> String {
    guard let last = base.last, !last.isWhitespace else { return "" }
    if let first = next.first, ",.;:!?)".contains(first) { return "" }
    return " "
  }
}
