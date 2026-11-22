import Foundation

public struct AnswerChartSpec: Equatable, Sendable {
  public enum Kind: String, Equatable, Sendable {
    case bar, stacked, line, area, pie
  }

  public enum Unit: Equatable, Sendable {
    case amount, percent, count
  }

  public enum Cell: Equatable, Sendable {
    case text(String)
    case number(Double)

    public var label: String {
      switch self {
      case .text(let value): value
      case .number(let value): AnswerChartSpec.numberText(value)
      }
    }

    public var number: Double? {
      if case .number(let value) = self { return value }
      return nil
    }
  }

  public typealias Row = [String: Cell]

  public let kind: Kind
  public let title: String
  public let xKey: String
  public let series: [String]
  public let data: [Row]
  public let rows: [Row]
  public let columns: [String]
  public let unit: Unit?
  public var seriesLabels: [String: String] = [:]

  public static let languages: Set<String> = ["flint", "flint-chart"]

  static let kinds: [String: Kind] = [
    "bar chart": .bar, "grouped bar chart": .bar, "stacked bar chart": .stacked, "line chart": .line,
    "area chart": .area, "pie chart": .pie,
  ]

  static let units: [String: Unit] = ["Amount": .amount, "Percentage": .percent, "Count": .count, "Quantity": .count]

  static let maxSeries = 8

  public static func numberText(_ value: Double) -> String {
    if value.rounded() == value, value.magnitude < 1e15 { return String(Int(value)) }
    return String(value)
  }

  public static func parse(_ code: String) -> AnswerChartSpec? {
    guard let data = code.data(using: .utf8),
      let parsed = try? JSONDecoder().decode(JSONValue.self, from: data),
      let root = parsed.objectValue,
      let dataObject = root["data"]?.objectValue,
      let spec = root["chart_spec"]?.objectValue,
      let values = dataObject["values"]?.arrayValue, !values.isEmpty
    else { return nil }
    let rows = values.compactMap(\.objectValue)
    guard rows.count == values.count else { return nil }
    guard let chartType = spec["chartType"]?.stringValue, let kind = kinds[chartType.lowercased()] else { return nil }
    let encodings = spec["encodings"]?.objectValue ?? [:]
    let title = spec["title"]?.stringValue ?? ""
    let semantic = root["semantic_types"]?.objectValue ?? [:]
    func field(_ channel: String) -> String? { encodings[channel]?["field"]?.stringValue }
    func unit(_ key: String) -> Unit? { semantic[key]?.stringValue.flatMap { units[$0] } }
    let color = field("color")

    if kind == .pie {
      guard let value = field("size") ?? field("y") ?? field("theta"), let name = color ?? field("x") else { return nil }
      let measure = measureKey(value, avoiding: [name])
      let pie: [Row] = rows.compactMap { row in
        guard let amount = number(row[value]), let label = cell(row[name]) else { return nil }
        return makeRow([(name, .text(label.label)), (measure, .number(amount))])
      }
      guard !pie.isEmpty else { return nil }
      return AnswerChartSpec(
        kind: kind, title: title, xKey: name, series: [measure], data: pie, rows: pie, columns: [name, measure],
        unit: unit(value))
    }

    guard let x = field("x"), let y = field("y") else { return nil }
    guard let color else {
      let measure = measureKey(y, avoiding: [x])
      let plain: [Row] = rows.compactMap { row in
        guard let label = cell(row[x]), let amount = number(row[y]) else { return nil }
        return makeRow([(x, label), (measure, .number(amount))])
      }
      guard !plain.isEmpty else { return nil }
      return AnswerChartSpec(
        kind: kind, title: title, xKey: x, series: [measure], data: plain, rows: plain, columns: [x, measure],
        unit: unit(y))
    }
    let measure = measureKey(y, avoiding: [x, color])

    var labels: [String] = []
    for row in rows {
      guard cell(row[x]) != nil, let group = cell(row[color]), number(row[y]) != nil else { continue }
      if !labels.contains(group.label) { labels.append(group.label) }
    }
    let keys = seriesKeys(labels, reserving: x)
    var order: [String] = []
    var series: [String] = []
    var wide: [String: Row] = [:]
    var long: [Row] = []
    for row in rows {
      guard let label = cell(row[x]), let group = cell(row[color]), let amount = number(row[y]) else { continue }
      let key = label.label
      let name = keys[group.label] ?? group.label
      if !series.contains(name) { series.append(name) }
      if wide[key] == nil {
        order.append(key)
        wide[key] = [x: label]
      }
      let previous = wide[key]?[name]?.number ?? 0
      wide[key]?[name] = .number(previous + amount)
      long.append(makeRow([(x, label), (color, group), (measure, .number(amount))]))
    }
    guard !series.isEmpty, series.count <= maxSeries else { return nil }
    var pivoted = AnswerChartSpec(
      kind: kind, title: title, xKey: x, series: series, data: order.compactMap { wide[$0] }, rows: long,
      columns: [x, color, measure], unit: unit(y))
    pivoted.seriesLabels = Dictionary(keys.map { ($0.value, $0.key) }, uniquingKeysWith: { first, _ in first })
    return pivoted
  }

  static func seriesKeys(_ labels: [String], reserving field: String) -> [String: String] {
    var taken = Set(labels).union([field])
    var keys: [String: String] = [:]
    for label in labels {
      guard label == field else {
        keys[label] = label
        continue
      }
      var counter = 2
      var candidate = "\(label)#\(counter)"
      while taken.contains(candidate) {
        counter += 1
        candidate = "\(label)#\(counter)"
      }
      taken.insert(candidate)
      keys[label] = candidate
    }
    return keys
  }

  static func measureKey(_ field: String, avoiding taken: [String]) -> String {
    var key = field
    while taken.contains(key) { key += "_value" }
    return key
  }

  static func makeRow(_ pairs: [(String, Cell)]) -> Row {
    Dictionary(pairs, uniquingKeysWith: { _, last in last })
  }

  static func cell(_ value: JSONValue?) -> Cell? {
    switch value {
    case .number(let number)? where number.isFinite: .number(number)
    case .string(let text)?: .text(text)
    default: nil
    }
  }

  static func number(_ value: JSONValue?) -> Double? {
    switch value {
    case .number(let number)? where number.isFinite: return number
    case .string(let text)?:
      let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !trimmed.isEmpty, let number = Double(trimmed), number.isFinite else { return nil }
      return number
    default: return nil
    }
  }

  public var displayTitle: String {
    title.isEmpty ? Self.readableName(series.first.map { seriesLabels[$0] ?? $0 } ?? "Chart") : title
  }

  public var meta: String {
    let points = data.count
    if kind == .pie { return "\(points) \(points == 1 ? "slice" : "slices")" }
    return "\(Self.readableName(xKey)) · \(points) \(points == 1 ? "point" : "points")"
  }

  public var isPivoted: Bool { columns.count == 3 }

  public func seriesName(_ key: String) -> String {
    seriesLabels[key] ?? (isPivoted ? key : Self.readableName(key))
  }

  public var tsv: String {
    let header = columns.map(Self.safeCell).joined(separator: "\t")
    let lines = rows.map { row in
      columns.map { column -> String in
        switch row[column] {
        case .text(let value)?: Self.safeCell(value)
        case .number(let value)?: Self.numberText(value)
        case nil: ""
        }
      }
      .joined(separator: "\t")
    }
    return ([header] + lines).joined(separator: "\n")
  }

  static let formulaLeads: Set<Character> = ["=", "+", "-", "@", "\t", "\r"]

  public static func safeCell(_ value: String) -> String {
    let flat = String(value.unicodeScalars.map { "\n\r\t".unicodeScalars.contains($0) ? " " : Character($0) })
    guard let first = value.unicodeScalars.first, formulaLeads.contains(Character(first)) else { return flat }
    return "'" + flat
  }

  static let properWords: [String: String] = [
    "linear": "Linear", "slack": "Slack", "github": "GitHub", "gh": "GitHub", "jira": "Jira", "crm": "CRM",
    "notion": "Notion", "hubspot": "HubSpot", "salesforce": "Salesforce", "keboola": "Keboola", "stripe": "Stripe",
    "gmail": "Gmail", "sentry": "Sentry", "amplitude": "Amplitude", "fx": "FX", "aws": "AWS", "gcp": "GCP",
    "sow": "SOW", "ec2": "EC2", "bq": "BigQuery", "kpi": "KPI", "mrr": "MRR", "arr": "ARR", "api": "API",
    "sql": "SQL", "id": "ID",
  ]

  public static func readableName(_ raw: String) -> String {
    let words = raw.split(whereSeparator: { $0 == "_" || $0 == "-" || $0.isWhitespace })
      .map { properWords[$0.lowercased()] ?? $0.lowercased() }
      .joined(separator: " ")
    guard let first = words.first else { return raw }
    return first.uppercased() + words.dropFirst()
  }
}
