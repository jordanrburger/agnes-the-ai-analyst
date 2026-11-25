import AgnesCore
import Foundation

enum ArtifactView: String, CaseIterable, Identifiable, Sendable {
  case all
  case mine
  case shared
  case watching
  case phone

  var id: String { rawValue }

  var title: String {
    switch self {
    case .all: PhoneText.scopeAll
    case .mine: PhoneText.scopeMine
    case .shared: PhoneText.scopeShared
    case .watching: PhoneText.scopeWatching
    case .phone: OfflineText.scope
    }
  }
}

struct ArtifactViewStore {
  static let prefix = "artifactView."
  let defaults: UserDefaults

  private func key(_ session: AuthSession) -> String {
    Self.prefix + session.origin + "|" + (session.email.isEmpty ? session.tokenID : session.email.lowercased())
  }

  func load(_ session: AuthSession) -> ArtifactView {
    defaults.string(forKey: key(session)).flatMap(ArtifactView.init) ?? .all
  }

  func save(_ view: ArtifactView, for session: AuthSession) { defaults.set(view.rawValue, forKey: key(session)) }
}

enum ArtifactSort: String, CaseIterable, Identifiable, Sendable {
  case relevance
  case updated
  case created
  case title

  static let browsing: [ArtifactSort] = [.updated, .created, .title]

  var id: String { rawValue }

  var title: String {
    switch self {
    case .relevance: PhoneText.sortRelevance
    case .updated: PhoneText.sortUpdated
    case .created: PhoneText.sortCreated
    case .title: PhoneText.sortTitle
    }
  }
}

struct FilterValue: Hashable, Sendable {
  let id: String
  let title: String
}

enum ArtifactFilterKind: String, CaseIterable, Identifiable, Sendable {
  case space
  case owner
  case status
  case label
  case tag
  case data

  var id: String { rawValue }

  var title: String {
    switch self {
    case .space: PhoneText.space
    case .owner: PhoneText.filterOwner
    case .status: PhoneText.filterStatus
    case .label: PhoneText.filterLabel
    case .tag: PhoneText.filterTag
    case .data: PhoneText.filterData
    }
  }

  var parameter: String {
    switch self {
    case .space: "space"
    case .owner: "owner"
    case .status: "status"
    case .label: "tag"
    case .tag: "keyword"
    case .data: "has_live_data"
    }
  }
}

struct ArtifactFilters: Equatable, Sendable {
  static let statuses = [
    FilterValue(id: "draft", title: PhoneText.statusDraft), FilterValue(id: "final", title: PhoneText.statusFinal),
  ]
  static let data = [
    FilterValue(id: "true", title: PhoneText.dataLive), FilterValue(id: "false", title: PhoneText.dataStatic),
  ]

  private var values: [ArtifactFilterKind: FilterValue] = [:]

  subscript(kind: ArtifactFilterKind) -> FilterValue? {
    get { values[kind] }
    set { values[kind] = newValue }
  }

  var count: Int { values.count }
  var isEmpty: Bool { values.isEmpty }
  var chosen: [ArtifactFilterKind] { ArtifactFilterKind.allCases.filter { values[$0] != nil } }

  func without(_ kind: ArtifactFilterKind) -> ArtifactFilters {
    var copy = self
    copy[kind] = nil
    return copy
  }
}

struct ArtifactQuery: Equatable, Sendable {
  static let termLimit = 200

  var view: ArtifactView = .all
  var term = ""
  var sort: ArtifactSort = .updated
  var filters = ArtifactFilters()
  var onlySpaces = false

  init(
    view: ArtifactView = .all, term: String = "", sort: ArtifactSort = .updated,
    filters: ArtifactFilters = ArtifactFilters(), onlySpaces: Bool = false
  ) {
    self.view = view
    self.term = String(term.trimmingCharacters(in: .whitespacesAndNewlines).prefix(Self.termLimit))
    self.sort = sort
    self.filters = filters
    self.onlySpaces = onlySpaces
  }

  var searching: Bool { !term.isEmpty }
  var showsPhoneFirst: Bool { searching && !narrowed }
  var narrowed: Bool { view != .all || !filters.isEmpty }

  func keeps(_ row: ArtifactSummary) -> Bool { view != .shared || row.sentToMe }

  func listItems(offset: Int, limit: Int) -> [URLQueryItem] {
    facetItems + [
      URLQueryItem(name: "sort", value: sort.rawValue),
      URLQueryItem(name: "limit", value: String(limit)),
      URLQueryItem(name: "offset", value: String(offset)),
    ]
  }

  var facetItems: [URLQueryItem] {
    var items = [
      URLQueryItem(name: "view", value: view == .mine || view == .shared ? view.rawValue : "all"),
      URLQueryItem(name: "include_trashed", value: "false"),
    ]
    if view == .watching { items.append(URLQueryItem(name: "watching", value: "true")) }
    if onlySpaces {
      items.append(URLQueryItem(name: "is_space", value: "true"))
    } else if !searching {
      items.append(URLQueryItem(name: "is_space", value: "false"))
    }
    if searching { items.append(URLQueryItem(name: "q", value: term)) }
    for kind in filters.chosen {
      items.append(URLQueryItem(name: kind.parameter, value: filters[kind]?.id))
    }
    return items
  }
}

struct FacetChoice: Identifiable, Equatable, Sendable {
  let value: FilterValue
  let count: Int?

  var id: String { value.id }
}

extension FacetChoice {
  static let exactLimit = 40

  static func shown(_ all: [FacetChoice], term: String, of kind: ArtifactFilterKind) -> [FacetChoice] {
    let term = term.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !term.isEmpty else { return all }
    let found = all.filter { $0.value.title.localizedStandardContains(term) }
    let exact = term.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ")
    guard kind == .tag, exact.unicodeScalars.count <= exactLimit,
      !all.contains(where: { $0.value.title.compare(exact, options: .caseInsensitive) == .orderedSame })
    else { return found }
    return found + [FacetChoice(value: FilterValue(id: exact, title: exact), count: nil)]
  }
}

struct ArtifactFacets: Equatable, Sendable {
  let total: Int?
  private let choices: [ArtifactFilterKind: [FacetChoice]]

  static func showTitle(_ facets: ArtifactFacets?, of counted: ArtifactQuery?, draft: ArtifactQuery) -> String {
    guard counted == draft, let total = facets?.total else { return PhoneText.showResults }
    return PhoneText.showCount(total)
  }

  func offers(_ kind: ArtifactFilterKind) -> Bool { choices[kind] != nil }

  func choices(_ kind: ArtifactFilterKind) -> [FacetChoice] { choices[kind] ?? [] }

  static func decode(_ value: JSONValue) -> ArtifactFacets {
    func rows(_ key: String, _ id: String, _ title: String?) -> [FacetChoice]? {
      value[key]?.arrayValue?.compactMap { row in
        guard let raw = row[id]?.stringValue, !raw.isEmpty else { return nil }
        let name = title.flatMap { row[$0]?.stringValue }.flatMap { $0.isEmpty ? nil : $0 }
        return FacetChoice(value: FilterValue(id: raw, title: name ?? raw), count: row["count"]?.intValue)
      }
    }
    var choices: [ArtifactFilterKind: [FacetChoice]] = [:]
    choices[.space] = rows("spaces", "space", "title")
    choices[.owner] = rows("owners", "user_id", "name")
    choices[.label] = rows("my_labels", "tag", nil)
    choices[.tag] = rows("topics", "topic", nil)
    choices[.status] = ArtifactFilters.statuses.map {
      FacetChoice(value: $0, count: value["status"]?[$0.id]?.intValue)
    }
    choices[.data] = ArtifactFilters.data.map { FacetChoice(value: $0, count: nil) }
    return ArtifactFacets(total: value["total"]?.intValue, choices: choices)
  }
}

struct RecentEntry: Identifiable, Equatable, Sendable {
  let id: String
  let title: String
  let openedAt: Date
  var ownerName: String?
  var isFinal = false
  var coverURL: String?
  var changed = false
  var isSpace = false
  var publicLink: URL?

  static func publicLink(_ row: JSONValue) -> URL? {
    guard row["web_url"]?.stringValue?.isEmpty ?? true, let raw = row["reader_url"]?.stringValue,
      let parts = URLComponents(string: raw), parts.scheme?.lowercased() == "https", parts.host?.isEmpty == false,
      parts.user == nil, parts.password == nil
    else { return nil }
    return parts.url
  }

  var route: ScreenRoute {
    let route = ArtifactRoute(id: id, title: title)
    return isSpace ? .space(route) : .artifact(route)
  }
}

struct RecentPage: Equatable, Sendable {
  let entries: [RecentEntry]
  let closed: Set<String>
  let cursor: String?

  static func error(_ error: Error) -> APIError {
    if let known = error as? APIError { return known }
    switch OfflineFailure.of(error) {
    case .unauthorized: return .unauthorized
    case .denied: return .server(status: 404, code: nil, message: nil)
    case .unreadable, .refused: return .invalidResponse
    case .rateLimited(let seconds): return .rateLimited(retryAfterSeconds: seconds)
    case .unavailable, .closed: return .transport("")
    }
  }

  static func decode(_ value: JSONValue) throws -> RecentPage {
    guard let rows = value["items"]?.arrayValue else { throw APIError.invalidResponse }
    var closed: Set<String> = []
    let entries = rows.compactMap { row -> RecentEntry? in
      guard let id = row["artifact_id"]?.stringValue, !id.isEmpty else { return nil }
      guard row["accessible"]?.boolValue == true, row["status"]?.stringValue != "trashed" else {
        closed.insert(id)
        return nil
      }
      guard let opened = row["last_opened_at"]?.stringValue.flatMap(RelativeStamp.parse) else { return nil }
      let title = row["title"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
      return RecentEntry(
        id: id, title: title.isEmpty ? PhoneText.untitled : title, openedAt: opened,
        ownerName: row["owner_name"]?.stringValue, isFinal: row["status"]?.stringValue == "final",
        coverURL: row["cover_url"]?.stringValue, changed: row["changed_since_opened"]?.boolValue ?? false,
        publicLink: RecentEntry.publicLink(row))
    }
    let cursor = value["next_cursor"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 }
    return RecentPage(entries: entries, closed: closed, cursor: cursor)
  }
}

struct RecentDay: Identifiable, Equatable {
  let day: Date
  let entries: [RecentEntry]

  var id: Date { day }

  static func grouped(_ entries: [RecentEntry], calendar: Calendar = .current) -> [RecentDay] {
    var days: [RecentDay] = []
    for entry in entries {
      let day = calendar.startOfDay(for: entry.openedAt)
      if let last = days.last, last.day == day {
        days[days.count - 1] = RecentDay(day: day, entries: last.entries + [entry])
      } else {
        days.append(RecentDay(day: day, entries: [entry]))
      }
    }
    return days
  }

  func title(now: Date = Date(), calendar: Calendar = .current) -> String {
    if calendar.isDate(day, inSameDayAs: now) { return PhoneText.today }
    if let before = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(day, inSameDayAs: before) {
      return PhoneText.yesterdayHeader
    }
    let sameYear = calendar.component(.year, from: day) == calendar.component(.year, from: now)
    let style = Date.FormatStyle.dateTime.weekday(.wide).day().month(.wide)
    return day.formatted(sameYear ? style : style.year())
  }
}

enum ContinueList {
  static let shown = 3
  static let tie: TimeInterval = 60

  static func merge(server: [RecentEntry], local: [RecentEntry], closed: Set<String> = []) -> [RecentEntry] {
    var byID: [String: RecentEntry] = [:]
    for entry in server where byID[entry.id].map({ $0.openedAt < entry.openedAt }) ?? true { byID[entry.id] = entry }
    let listed = Set(byID.keys)
    for entry in local where !closed.contains(entry.id) {
      guard let known = byID[entry.id] else {
        byID[entry.id] = entry
        continue
      }
      let margin = listed.contains(entry.id) ? tie : 0
      guard entry.openedAt.timeIntervalSince(known.openedAt) > margin else { continue }
      byID[entry.id] = RecentEntry(
        id: known.id, title: known.title, openedAt: entry.openedAt, ownerName: known.ownerName, isFinal: known.isFinal,
        coverURL: known.coverURL, changed: listed.contains(entry.id) ? false : known.changed,
        isSpace: known.isSpace || entry.isSpace, publicLink: known.publicLink)
    }
    return byID.values.sorted { ($0.openedAt, $1.id) > ($1.openedAt, $0.id) }
  }
}

enum SpaceOrder {
  static let tiles = 6
  static let compactTiles = 4

  static func sorted(_ spaces: [ArtifactSummary], opened: [String: Date]) -> [ArtifactSummary] {
    spaces.map { (row: $0, opened: opened[$0.id], updated: RelativeStamp.parse($0.updatedAt ?? "")) }
      .sorted { left, right in
        if left.opened != right.opened { return (left.opened ?? .distantPast) > (right.opened ?? .distantPast) }
        if left.updated != right.updated { return (left.updated ?? .distantPast) > (right.updated ?? .distantPast) }
        return left.row.title.localizedCaseInsensitiveCompare(right.row.title) == .orderedAscending
      }
      .map(\.row)
  }
}
