import AgnesCore
import Foundation

enum NumberStatus: String, Codable, Equatable, Sendable {
  case ready
  case stale
  case unavailable
  case pending
}

struct WatchedNumber: Codable, Equatable, Identifiable, Sendable {
  let id: String
  let name: String
  let status: NumberStatus
  let value: Double?
  let previous: Double?
  let unit: String?
  let period: String?
  let source: String?
  let refreshedAt: String?

  var change: NumberChange? { NumberChange.of(value: value, previous: previous, unit: unit) }
}

struct FindingLine: Codable, Equatable, Identifiable, Sendable {
  let id: String
  let attentionRevision: Int
  let headline: String
  let severity: String?

  var deliveryKey: String { "\(id):\(attentionRevision)" }
}

struct WatchedNumbers: Codable, Equatable, Sendable {
  enum Origin: String, Codable, Sendable {
    case monitoring
    case pins
  }

  static let maxNumbers = 4
  static let maxFindings = 3
  static let staleAfter: Double = 48 * 60 * 60

  var numbers: [WatchedNumber]
  var findings: [FindingLine]
  var origin: Origin

  static func fromBrief(_ value: JSONValue) -> WatchedNumbers {
    var numbers: [WatchedNumber] = []
    for set in value["data"]?.arrayValue ?? [] {
      let evaluation = set["evaluation"].flatMap { $0.isNull ? nil : $0 }
      let result = evaluation?["result"].flatMap { $0.isNull ? nil : $0 } ?? evaluation?["last_known"]
      let observations = result?["observations"]?.arrayValue ?? []
      let outdated = evaluation?["outdated"]?.boolValue == true || evaluation?["data_stale"]?.boolValue == true
      for indicator in set["indicators"]?.arrayValue ?? [] {
        guard numbers.count < maxNumbers, let indicatorID = nonEmptyText(indicator["id"]) else { continue }
        guard let observation = observations.first(where: { $0["indicator_id"]?.stringValue == indicatorID }) else {
          numbers.append(
            WatchedNumber(
              id: indicatorID, name: nonEmptyText(indicator["name"]) ?? PhoneText.untitled, status: .pending,
              value: nil, previous: nil, unit: nil, period: nil, source: sourceLabel(indicator["source"]),
              refreshedAt: nil))
          continue
        }
        var status = NumberStatus(rawValue: observation["status"]?.stringValue ?? "") ?? .unavailable
        if status == .ready, outdated { status = .stale }
        numbers.append(
          WatchedNumber(
            id: indicatorID,
            name: nonEmptyText(observation["name"]) ?? nonEmptyText(indicator["name"]) ?? PhoneText.untitled,
            status: status,
            value: finite(observation["value"]),
            previous: finite(observation["previous"]),
            unit: nonEmptyText(observation["unit"]),
            period: nonEmptyText(observation["period"]),
            source: sourceLabel(observation["source"] ?? indicator["source"]),
            refreshedAt: nonEmptyText(observation["refreshed_at"])))
      }
    }
    let findings = (value["findings"]?.arrayValue ?? []).compactMap { raw -> FindingLine? in
      guard raw["status"]?.stringValue == "open", raw["new"]?.boolValue == true,
        let id = nonEmptyText(raw["id"]), let revision = raw["attention_revision"]?.intValue,
        let headline = nonEmptyText(raw["headline"])
      else { return nil }
      return FindingLine(id: id, attentionRevision: revision, headline: headline, severity: nonEmptyText(raw["severity"]))
    }
    return WatchedNumbers(numbers: numbers, findings: Array(findings.prefix(maxFindings)), origin: .monitoring)
  }

  static func sourceLabel(_ source: JSONValue?) -> String? {
    guard let source else { return nil }
    switch source["kind"]?.stringValue {
    case "metric":
      return nonEmptyText(source["metric"]) ?? nonEmptyText(source["metric_id"])
    case "app":
      let parts = [nonEmptyText(source["app"]), nonEmptyText(source["metric"])].compactMap { $0 }
      return parts.isEmpty ? nil : parts.joined(separator: " · ")
    case "artifact":
      return nonEmptyText(source["query_name"]) ?? nonEmptyText(source["artifact_id"])
    case "usage":
      return nonEmptyText(source["key"])
    default:
      return nil
    }
  }

  static func shownPins(_ value: JSONValue) -> [JSONValue] {
    let pins = (value["pins"]?.arrayValue ?? []).filter { $0["available"]?.boolValue == true }
      .sorted { ($0["position"]?.intValue ?? 0) < ($1["position"]?.intValue ?? 0) }
    return Array(pins.prefix(maxNumbers))
  }

  static func fromPins(_ value: JSONValue, liveValues: [String: JSONValue] = [:]) -> [WatchedNumber] {
    shownPins(value).compactMap { pin in
      guard let id = nonEmptyText(pin["id"]) else { return nil }
      let name =
        nonEmptyText(pin["query_description"]) ?? nonEmptyText(pin["artifact_title"])
        ?? nonEmptyText(pin["query_name"]) ?? PhoneText.untitled
      let source = nonEmptyText(pin["artifact_title"])
      guard let result = liveValues[id] ?? pin["last_value"].flatMap({ $0.isNull ? nil : $0 }),
        nonEmptyText(result["error"]) == nil
      else {
        return WatchedNumber(
          id: id, name: name, status: .unavailable, value: nil, previous: nil, unit: nil, period: nil, source: source,
          refreshedAt: nil)
      }
      let rows = rowsOf(result)
      let series = rows.count > 1 && rows.allSatisfy { $0.cell("period") != nil }
      let current = series ? rows.last : rows.first
      let value = current.flatMap(valueOf)
      let previous = series ? valueOf(rows[rows.count - 2]) : current.flatMap { number($0.cell("previous")) }
      let stale = (result["stale_seconds"]?.doubleValue ?? 0) > staleAfter
      return WatchedNumber(
        id: id, name: name, status: value == nil ? .unavailable : (stale ? .stale : .ready), value: value,
        previous: previous, unit: current.flatMap { nonEmptyText($0.cell("unit")) },
        period: series ? current.flatMap { text($0.cell("period")) } : nil, source: source,
        refreshedAt: nonEmptyText(result["refreshed_at"]))
    }
  }

  struct Row {
    let cells: [(name: String, value: JSONValue)]

    func cell(_ name: String) -> JSONValue? {
      cells.first { $0.name == name }?.value
    }
  }

  static func rowsOf(_ result: JSONValue) -> [Row] {
    let names = (result["columns"]?.arrayValue ?? []).map { column -> String in
      column.stringValue ?? column["name"]?.stringValue ?? ""
    }
    return (result["rows"]?.arrayValue ?? []).map { row in
      if let cells = row.arrayValue {
        return Row(
          cells: names.enumerated().compactMap { index, name in
            index < cells.count && !name.isEmpty ? (name, cells[index]) : nil
          })
      }
      let object = row.objectValue ?? [:]
      let listed = names.filter { object[$0] != nil }
      let rest = object.keys.filter { !listed.contains($0) }.sorted()
      return Row(cells: (listed + rest).map { ($0, object[$0]!) })
    }
  }

  static func valueOf(_ row: Row) -> Double? {
    if let named = number(row.cell("value")) { return named }
    for (name, value) in row.cells where !["previous", "target", "period"].contains(name) {
      if let found = number(value) { return found }
    }
    return nil
  }

  static func number(_ value: JSONValue?) -> Double? {
    if let double = finite(value) { return double }
    guard let raw = value?.stringValue?.trimmingCharacters(in: .whitespaces), !raw.isEmpty, let parsed = Double(raw),
      parsed.isFinite
    else { return nil }
    return parsed
  }

  private static func finite(_ value: JSONValue?) -> Double? {
    guard let double = value?.doubleValue, double.isFinite else { return nil }
    return double
  }

  private static func text(_ value: JSONValue?) -> String? {
    if let string = nonEmptyText(value) { return string }
    return value?.doubleValue.map { String(Int($0)) }
  }
}

func nonEmptyText(_ value: JSONValue?) -> String? {
  guard let raw = value?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
  return raw
}

enum NumberChange: Equatable, Sendable {
  case percent(Double)
  case points(Double)
  case difference(Double)

  static func of(value: Double?, previous: Double?, unit: String?) -> NumberChange? {
    guard let value, let previous, value.isFinite, previous.isFinite else { return nil }
    let delta = value - previous
    if unit == "%" { return .points(delta) }
    if previous == 0 { return delta == 0 ? nil : .difference(delta) }
    return .percent(delta / abs(previous) * 100)
  }

  var direction: Int {
    switch self {
    case .percent(let amount), .points(let amount), .difference(let amount): amount > 0 ? 1 : (amount < 0 ? -1 : 0)
    }
  }
}

enum HomeFormat {
  private static let currencies: Set<String> = ["USD", "EUR", "CZK", "GBP", "CHF", "PLN", "JPY", "CAD", "AUD"]

  static func value(_ value: Double, unit: String?) -> String {
    let upper = unit?.uppercased() ?? ""
    if currencies.contains(upper) {
      return value.formatted(.currency(code: upper).precision(.fractionLength(0...2)))
    }
    let figure = value.formatted(.number.precision(.fractionLength(0...2)))
    guard let unit, !unit.isEmpty else { return figure }
    return unit == "%" ? "\(figure) %" : "\(figure) \(unit)"
  }

  static func change(_ change: NumberChange, unit: String?) -> String {
    switch change {
    case .percent(let amount):
      return signed(amount.formatted(.number.precision(.fractionLength(0...1))), amount) + " %"
    case .points(let amount):
      return signed(amount.formatted(.number.precision(.fractionLength(0...1))), amount) + " " + PhoneText.percentPoints
    case .difference(let amount):
      return signed(value(abs(amount), unit: unit), amount)
    }
  }

  private static func signed(_ figure: String, _ amount: Double) -> String {
    let bare = figure.hasPrefix("-") || figure.hasPrefix("\u{2212}") ? String(figure.dropFirst()) : figure
    if amount > 0 { return "+" + bare }
    if amount < 0 { return "\u{2212}" + bare }
    return bare
  }
}

enum DayKind: String, Codable, CaseIterable, Sendable {
  case meetings
  case tasks

  var briefKind: String { self == .meetings ? "meeting" : "issue" }
}

struct DayItem: Codable, Equatable, Identifiable, Sendable {
  let id: String
  let title: String
  let url: String?
  let start: String?
  let end: String?
  let allDay: Bool
  let context: String?
  let statusName: String?
  let due: String?

  static func decode(_ value: JSONValue) -> DayItem? {
    guard let id = nonEmptyText(value["id"]) else { return nil }
    return DayItem(
      id: id, title: nonEmptyText(value["title"]) ?? PhoneText.untitled, url: nonEmptyText(value["url"]),
      start: nonEmptyText(value["start"]), end: nonEmptyText(value["end"]), allDay: value["all_day"]?.boolValue ?? false,
      context: nonEmptyText(value["context"]), statusName: nonEmptyText(value["status_name"]),
      due: nonEmptyText(value["due"]))
  }
}

struct DayFeed: Codable, Equatable, Sendable {
  enum State: String, Codable, Sendable {
    case ready
    case notConnected = "not_connected"
    case expired
    case unavailable
    case error
  }

  static let maxShown = 5

  let state: State
  let items: [DayItem]
  let message: String?
  let moreURL: String?

  static func decode(_ value: JSONValue) -> DayFeed {
    DayFeed(
      state: State(rawValue: value["state"]?.stringValue ?? "") ?? .error,
      items: (value["items"]?.arrayValue ?? []).compactMap(DayItem.decode),
      message: nonEmptyText(value["message"]),
      moreURL: nonEmptyText(value["more_url"]))
  }
}

struct BriefSource: Equatable, Identifiable, Sendable {
  let id: String
  let label: String
  let url: String?
}

struct BriefBullet: Equatable, Identifiable, Sendable {
  let id: Int
  let text: String
  let sources: [BriefSource]
}

struct DayBrief: Equatable, Sendable {
  let state: String
  let bullets: [BriefBullet]
  let nothingNew: Bool
  let preparedAt: String?
  let message: String?

  static func decode(_ value: JSONValue) -> DayBrief {
    var sources: [String: BriefSource] = [:]
    for raw in value["sources"]?.arrayValue ?? [] {
      guard let id = nonEmptyText(raw["id"]) else { continue }
      sources[id] = BriefSource(id: id, label: nonEmptyText(raw["label"]) ?? id, url: nonEmptyText(raw["url"]))
    }
    let bullets = (value["bullets"]?.arrayValue ?? []).enumerated().compactMap { index, raw -> BriefBullet? in
      guard let text = nonEmptyText(raw["text"]) else { return nil }
      let cited = (raw["sources"]?.arrayValue ?? []).compactMap { $0.stringValue.flatMap { sources[$0] } }
      return BriefBullet(id: index, text: text, sources: cited)
    }
    return DayBrief(
      state: value["state"]?.stringValue ?? "error", bullets: bullets,
      nothingNew: value["nothing_new"]?.boolValue ?? bullets.isEmpty, preparedAt: nonEmptyText(value["prepared_at"]),
      message: nonEmptyText(value["message"]))
  }
}

enum DayTime {
  static func line(_ item: DayItem, kind: DayKind) -> String? {
    switch kind {
    case .meetings:
      if item.allDay { return PhoneText.allDay }
      guard let start = item.start.flatMap(RelativeStamp.parse) else { return nil }
      return start.formatted(date: .omitted, time: .shortened)
    case .tasks:
      return metaLine([item.context, item.statusName])
    }
  }
}
