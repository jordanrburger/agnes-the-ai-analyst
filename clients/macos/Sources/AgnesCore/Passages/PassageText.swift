import Foundation

public struct PassageAnchor: Codable, Hashable, Sendable {
  public let exact: String
  public var prefix = ""
  public var suffix = ""

  public init(exact: String, prefix: String = "", suffix: String = "") {
    self.exact = exact
    self.prefix = prefix
    self.suffix = suffix
  }

  public static func == (left: PassageAnchor, right: PassageAnchor) -> Bool {
    left.exact.utf8.elementsEqual(right.exact.utf8) && left.prefix.utf8.elementsEqual(right.prefix.utf8)
      && left.suffix.utf8.elementsEqual(right.suffix.utf8)
  }
}

public enum PassagePlace: Equatable, Sendable {
  case found(Range<Int>)
  case missing
  case ambiguous

  public var range: Range<Int>? {
    if case .found(let range) = self { return range }
    return nil
  }
}

public struct PassageSelection: Hashable, Sendable {
  public let anchor: PassageAnchor
  public var threadIDs: [String] = []

  public init(anchor: PassageAnchor, threadIDs: [String] = []) {
    self.anchor = anchor
    self.threadIDs = threadIDs
  }
}

public struct PassageMark: Equatable, Sendable {
  public let id: String
  public let anchor: PassageAnchor
  public let open: Bool
  public var isWaiting = false

  public init(id: String, anchor: PassageAnchor, open: Bool, isWaiting: Bool = false) {
    self.id = id
    self.anchor = anchor
    self.open = open
    self.isWaiting = isWaiting
  }
}

public enum PassageLimits {
  public static let exact = 2_000
  public static let context = 32
  public static let text = 1_000_000
  public static let selected = 8_000
  public static let marks = 200
  public static let occurrences = 1_000
  public static let phraseMatches = 64
}

public final class PassageText: Sendable {
  private struct Flat: Sendable {
    let units: [UInt16]
    let starts: [Int]
    let ends: [Int]
  }

  private let units: [UInt16]
  private let flat: Flat

  public init(_ text: String) {
    units = Array(text.utf16)
    flat = Self.collapse(units)
  }

  public func quoted(start: Int, end: Int, selected: String) -> (anchor: PassageAnchor, range: Range<Int>?)? {
    if start >= 0, end > start, end <= units.count { return quoted(start..<end) }
    let wanted = Array(selected.utf16)
    guard wanted.contains(where: { !Self.isSpace($0) }) else { return nil }
    if let at = Self.occurrences(of: wanted, in: units, limit: 1).first { return quoted(at..<(at + wanted.count)) }
    if let range = loose(wanted, limit: 1).first { return quoted(range) }
    return Self.quote(selected).map { (PassageAnchor(exact: $0), nil) }
  }

  public func quoted(_ range: Range<Int>) -> (anchor: PassageAnchor, range: Range<Int>?)? {
    guard range.lowerBound >= 0, range.upperBound <= units.count else { return nil }
    let bounds = Self.bounds(units, range)
    guard !bounds.isEmpty else { return nil }
    var before = max(0, bounds.lowerBound - PassageLimits.context)
    if before < bounds.lowerBound, Self.isLow(units[before]) { before += 1 }
    var after = min(units.count, bounds.upperBound + PassageLimits.context)
    if after > bounds.upperBound, Self.isHigh(units[after - 1]) { after -= 1 }
    let anchor = PassageAnchor(
      exact: String(decoding: units[bounds], as: UTF16.self),
      prefix: String(decoding: units[before..<bounds.lowerBound], as: UTF16.self),
      suffix: String(decoding: units[bounds.upperBound..<after], as: UTF16.self))
    return (anchor, bounds)
  }

  public func locate(_ anchor: PassageAnchor) -> PassagePlace {
    let exact = Array(anchor.exact.utf16)
    guard exact.count <= PassageLimits.exact * 2, exact.contains(where: { !Self.isSpace($0) }) else { return .missing }
    let raw = Self.best(exact, in: units, prefix: Array(anchor.prefix.utf16), suffix: Array(anchor.suffix.utf16))
    if raw != .missing { return raw }
    var needle = Self.collapse(exact).units
    if needle.first == 32 { needle.removeFirst() }
    if needle.last == 32 { needle.removeLast() }
    let place = Self.best(
      needle, in: flat.units, prefix: Self.collapse(Array(anchor.prefix.utf16)).units,
      suffix: Self.collapse(Array(anchor.suffix.utf16)).units)
    guard let range = place.range else { return place }
    return .found(flat.starts[range.lowerBound]..<flat.ends[range.upperBound - 1])
  }

  public func matches(_ phrase: String) -> [[Range<Int>]] {
    let wanted = Array(phrase.trimmingCharacters(in: .whitespacesAndNewlines).utf16)
    let limit = PassageLimits.phraseMatches + 1
    let collapsed = Self.collapse(wanted).units
    let raw = Self.occurrences(of: wanted, in: units, limit: limit).map { $0..<($0 + wanted.count) }
    let spaced = Self.occurrences(of: collapsed, in: flat.units, limit: limit).map {
      flat.starts[$0]..<flat.ends[$0 + collapsed.count - 1]
    }
    return [raw, spaced, uncased(collapsed, limit: limit), loose(wanted, limit: limit)]
  }

  public static func choose(_ tiers: [[Range<Int>]], visible: Set<Range<Int>>) -> PassagePlace {
    for shown in [tiers.map { $0.filter(visible.contains) }, tiers] {
      for (matches, all) in zip(shown, tiers) {
        if all.count > PassageLimits.phraseMatches || matches.count > 1 { return .ambiguous }
        if let only = matches.first { return .found(only) }
      }
    }
    return .missing
  }

  public static func quote(_ text: String) -> String? {
    let units = Array(text.utf16)
    let bounds = bounds(units, 0..<units.count)
    return bounds.isEmpty ? nil : String(decoding: units[bounds], as: UTF16.self)
  }

  public static func occurrences(of needle: [UInt16], in hay: [UInt16], limit: Int) -> [Int] {
    guard !needle.isEmpty, needle.count <= hay.count, limit > 0 else { return [] }
    var fallback = [Int](repeating: 0, count: needle.count)
    var length = 0
    for index in 1..<max(1, needle.count) {
      while length > 0, needle[index] != needle[length] { length = fallback[length - 1] }
      if needle[index] == needle[length] { length += 1 }
      fallback[index] = length
    }
    var found: [Int] = []
    var matched = 0
    for index in hay.indices {
      while matched > 0, hay[index] != needle[matched] { matched = fallback[matched - 1] }
      if hay[index] == needle[matched] { matched += 1 }
      if matched == needle.count {
        found.append(index + 1 - matched)
        if found.count == limit { return found }
        matched = fallback[matched - 1]
      }
    }
    return found
  }

  public static func isSpace(_ unit: UInt16) -> Bool {
    switch unit {
    case 9...13, 32, 0xA0, 0x1680, 0x2000...0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF: true
    default: false
    }
  }

  private func uncased(_ needle: [UInt16], limit: Int) -> [Range<Int>] {
    let target = needle.flatMap(Self.lowered)
    var lowered: [UInt16] = []
    var map: [Int] = []
    lowered.reserveCapacity(flat.units.count)
    map.reserveCapacity(flat.units.count)
    for (index, unit) in flat.units.enumerated() {
      for lower in Self.lowered(unit) {
        lowered.append(lower)
        map.append(index)
      }
    }
    return Self.occurrences(of: target, in: lowered, limit: limit).map {
      flat.starts[map[$0]]..<flat.ends[map[$0 + target.count - 1]]
    }
  }

  private func loose(_ needle: [UInt16], limit: Int) -> [Range<Int>] {
    let target = needle.filter { !Self.isSpace($0) }.flatMap(Self.lowered)
    guard !target.isEmpty else { return [] }
    var squashed: [UInt16] = []
    var map: [Int] = []
    squashed.reserveCapacity(units.count)
    map.reserveCapacity(units.count)
    for (index, unit) in units.enumerated() where !Self.isSpace(unit) {
      for lower in Self.lowered(unit) {
        squashed.append(lower)
        map.append(index)
      }
    }
    return Self.occurrences(of: target, in: squashed, limit: limit).map { map[$0]..<(map[$0 + target.count - 1] + 1) }
  }

  private static func bounds(_ units: [UInt16], _ range: Range<Int>) -> Range<Int> {
    var start = range.lowerBound
    var end = range.upperBound
    while start < end, isSpace(units[start]) { start += 1 }
    while end > start, isSpace(units[end - 1]) { end -= 1 }
    if start < end, isLow(units[start]) { start += 1 }
    if end - start > PassageLimits.exact { end = start + PassageLimits.exact }
    if end > start, isHigh(units[end - 1]) { end -= 1 }
    while end > start, isSpace(units[end - 1]) { end -= 1 }
    return start..<max(start, end)
  }

  private static func best(_ needle: [UInt16], in hay: [UInt16], prefix: [UInt16], suffix: [UInt16]) -> PassagePlace {
    let found = occurrences(of: needle, in: hay, limit: PassageLimits.occurrences + 1)
    guard found.count <= PassageLimits.occurrences else { return .ambiguous }
    var winner = -1
    var score = -1
    var tied = false
    for at in found {
      let end = at + needle.count
      let before = hay[max(0, at - PassageLimits.context)..<at]
      let after = hay[end..<min(hay.count, end + PassageLimits.context)]
      let value =
        zip(before.reversed(), prefix.reversed()).prefix { $0 == $1 }.count
        + zip(after, suffix).prefix { $0 == $1 }.count
      if value > score {
        winner = at
        score = value
        tied = false
      } else if value == score {
        tied = true
      }
    }
    guard winner >= 0 else { return .missing }
    return tied ? .ambiguous : .found(winner..<(winner + needle.count))
  }

  private static func collapse(_ units: [UInt16]) -> Flat {
    var out: [UInt16] = []
    var starts: [Int] = []
    var ends: [Int] = []
    out.reserveCapacity(units.count)
    var index = 0
    while index < units.count {
      let start = index
      if isSpace(units[index]) {
        while index < units.count, isSpace(units[index]) { index += 1 }
        out.append(32)
      } else {
        out.append(units[index])
        index += 1
      }
      starts.append(start)
      ends.append(index)
    }
    return Flat(units: out, starts: starts, ends: ends)
  }

  private static func lowered(_ unit: UInt16) -> [UInt16] {
    if unit < 128 { return [(65...90).contains(unit) ? unit + 32 : unit] }
    guard let scalar = Unicode.Scalar(unit) else { return [unit] }
    return Array(scalar.properties.lowercaseMapping.utf16)
  }

  private static func isHigh(_ unit: UInt16) -> Bool { (0xD800...0xDBFF).contains(unit) }

  private static func isLow(_ unit: UInt16) -> Bool { (0xDC00...0xDFFF).contains(unit) }
}
