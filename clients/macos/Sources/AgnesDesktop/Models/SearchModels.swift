import Foundation

/// One search result's `open` field — spec 5.9: "so the desktop opens
/// natively when it can and in the browser otherwise". Final review, I6:
/// server Task 10 landed this field on `pd-desktop-web-ia-parity`
/// (`app/api/knowledge_search.py::_open_route`, verified read-only) —
/// exactly one of `native`/`path` is ever present. `native.key` is the same
/// `"<kind>:<id>"` shape a Library row's own `key` carries
/// (`app.library_model`'s `key` field), so a client that already knows how
/// to open a Library row (`AppModel.pendingLibraryRowKey`) knows how to
/// open this hit too — never a second id scheme.
public struct SearchNativeTarget: Decodable, Equatable, Sendable {
  public let destination: String
  public let key: String
}

public struct SearchOpen: Decodable, Equatable, Sendable {
  public let native: SearchNativeTarget?
  public let path: String?

  public init(native: SearchNativeTarget?, path: String?) {
    self.native = native
    self.path = path
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    native = try? c.decodeIfPresent(SearchNativeTarget.self, forKey: .native)
    path = try? c.decodeIfPresent(String.self, forKey: .path)
  }

  enum CodingKeys: String, CodingKey { case native, path }

  /// Where a click actually goes. `destination == "library"` is the only
  /// native destination the server emits today (`_NATIVE_SEARCH_KINDS`,
  /// currently just `plugin`); a `native` block naming some other
  /// destination this build does not recognize falls back to `path` when
  /// the server also sent one, matching the same "never a dead click when
  /// there is a usable fallback" rule the web's own `hrefFor` follows.
  public enum ResolvedAction: Equatable {
    case nativeLibrary(key: String)
    case browser(path: String)
    case none
  }

  public var resolvedAction: ResolvedAction {
    if let native, native.destination == "library" {
      return .nativeLibrary(key: native.key)
    }
    if let path {
      return .browser(path: path)
    }
    return .none
  }
}

/// One `results[]` row from the real `GET /api/knowledge/search` /
/// `agnes search --json` contract (verified against
/// `src/search/unified.py`, `src/ingest/retrieval.py` and
/// `app/api/knowledge_search.py`, read-only, on `pd-desktop-web-ia-parity`;
/// see `AgnesCLIProviding.parseSearch`).
///
/// The wire is FLAT (`{query, results, retrieval}`) with no `groups`
/// wrapper — each row's shape depends on its `type` (`table` | `metric` |
/// `glossary` | `plugin` | `knowledge` | `chunk`). This type decodes every
/// field any type carries; `displayTitle`/`displaySubtitle`/`id` project
/// the right ones per `type`, mirroring `app/web/static/js/global_search.js`'s
/// `titleFor`/`definitionFor` exactly (same field names, same fallbacks) —
/// where to OPEN a row, though, is `open` (final review, I6): the server
/// computes it (`_open_route`), so this type decodes it rather than
/// re-deriving `hrefFor`'s route table in Swift, which drifted from the
/// server the instant either side changed a route.
public struct SearchResultRow: Decodable, Equatable, Sendable, Identifiable {
  public let type: String
  public let score: Double?
  public let name: String?
  public let displayName: String?
  public let description: String?
  public let filename: String?
  public let text: String?
  public let title: String?
  public let snippet: String?
  public let term: String?
  public let definition: String?
  public let pivotHint: String?
  public let tableId: String?
  /// The wire `id` field — present on `metric`, `plugin`, `knowledge` and
  /// `glossary` rows only (a `table` row's identity is `tableId`, a `chunk`
  /// row's is `fileId` + `ordinal`).
  public let rowId: String?
  public let fileId: String?
  public let ordinal: Int?
  public let matchedOn: String?
  public let marketplaceId: String?
  public let slug: String?
  /// Final review, I6: always present on a real response (server Task 10);
  /// `nil` only for a fixture/build predating it, in which case this row
  /// simply has nowhere to open (`resolvedAction == .none`), never a
  /// client-guessed path.
  public let open: SearchOpen?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    type = c.value(.type, default: "")
    score = try? c.decodeIfPresent(Double.self, forKey: .score)
    name = try? c.decodeIfPresent(String.self, forKey: .name)
    displayName = try? c.decodeIfPresent(String.self, forKey: .displayName)
    description = try? c.decodeIfPresent(String.self, forKey: .description)
    filename = try? c.decodeIfPresent(String.self, forKey: .filename)
    text = try? c.decodeIfPresent(String.self, forKey: .text)
    title = try? c.decodeIfPresent(String.self, forKey: .title)
    snippet = try? c.decodeIfPresent(String.self, forKey: .snippet)
    term = try? c.decodeIfPresent(String.self, forKey: .term)
    definition = try? c.decodeIfPresent(String.self, forKey: .definition)
    pivotHint = try? c.decodeIfPresent(String.self, forKey: .pivotHint)
    tableId = try? c.decodeIfPresent(String.self, forKey: .tableId)
    rowId = try? c.decodeIfPresent(String.self, forKey: .rowId)
    fileId = try? c.decodeIfPresent(String.self, forKey: .fileId)
    ordinal = try? c.decodeIfPresent(Int.self, forKey: .ordinal)
    matchedOn = try? c.decodeIfPresent(String.self, forKey: .matchedOn)
    marketplaceId = try? c.decodeIfPresent(String.self, forKey: .marketplaceId)
    slug = try? c.decodeIfPresent(String.self, forKey: .slug)
    open = try? c.decodeIfPresent(SearchOpen.self, forKey: .open)
  }

  enum CodingKeys: String, CodingKey {
    case type, score, name, displayName, description, filename, text, title, snippet, term,
      definition, pivotHint, tableId, fileId, ordinal, matchedOn, marketplaceId, slug, open
    case rowId = "id"
  }

  /// Stable per-row SwiftUI identity. The wire has no single cross-type `id`
  /// field, so this is synthesized from whichever field uniquely identifies
  /// a row within its `type` — mirrors the `(type, id)` tie-break
  /// `src/search/unified.py`'s module doc describes for the merge itself.
  public var id: String {
    switch type {
    case "table": "table:\(tableId ?? name ?? "")"
    case "metric": "metric:\(rowId ?? name ?? "")"
    case "plugin": "plugin:\(rowId ?? name ?? "")"
    case "glossary": "glossary:\(rowId ?? term ?? "")"
    case "knowledge": "knowledge:\(rowId ?? title ?? "")"
    case "chunk": "chunk:\(fileId ?? filename ?? "")#\(ordinal ?? 0)"
    default: "\(type):\(name ?? title ?? "")"
    }
  }

  /// `global_search.js`'s `GROUPS` key — used to bucket the flat `results`
  /// array back into sections locally (spec's UI keeps the grouped look; the
  /// wire contract does not).
  public var groupKey: String { type }

  /// `global_search.js`'s `titleFor(hit)`, field-for-field.
  public var displayTitle: String {
    switch type {
    case "table": name ?? ""
    case "metric": displayName ?? name ?? ""
    case "glossary": term ?? ""
    case "plugin": displayName ?? name ?? ""
    case "knowledge": title ?? ""
    case "chunk": filename ?? ""
    default: ""
    }
  }

  /// `global_search.js`'s `definitionFor(hit)`: only the two definition-like
  /// types carry a second line — a table/knowledge/document hit is something
  /// you go TO, not something to preview inline.
  public var displaySubtitle: String? {
    switch type {
    case "glossary": definition
    case "metric": description
    default: nil
    }
  }

  /// Final review, I6: the server computes this (`_open_route`) and sends
  /// it on the wire as `open` — no client-side route table to keep in sync
  /// with `global_search.js`'s `hrefFor` (or drift from it the instant
  /// either side changes a route).
  public var resolvedAction: SearchOpen.ResolvedAction { open?.resolvedAction ?? .none }
}

/// A local, desktop-side grouping of the flat `results` array — never
/// decoded from the wire (see `SearchResultRow`'s doc comment).
public struct SearchGroup: Equatable, Sendable, Identifiable {
  public let key: String
  public let label: String
  public let results: [SearchResultRow]

  public var id: String { key }
}

/// `agnes search --json` / `GET /api/knowledge/search`'s real, flat body
/// (`{"query": ..., "results": [...], "retrieval": ...}` —
/// `cli/commands/search.py:65-72`, `app/api/knowledge_search.py:315`).
public struct SearchResponse: Decodable, Equatable, Sendable {
  public let query: String
  public let results: [SearchResultRow]
  public let retrieval: String?

  /// Desktop-only convenience (test doubles / defaults); the wire always
  /// goes through `init(from:)` below.
  public init(query: String = "", results: [SearchResultRow] = [], retrieval: String? = nil) {
    self.query = query
    self.results = results
    self.retrieval = retrieval
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    query = c.value(.query, default: "")
    results = c.value(.results, default: [])
    retrieval = try? c.decodeIfPresent(String.self, forKey: .retrieval)
  }

  enum CodingKeys: String, CodingKey { case query, results, retrieval }

  public var isEmpty: Bool { results.isEmpty }

  /// Local grouping for the popover, in the web's own fixed order
  /// (`global_search.js`'s `GROUPS`) — structured things first, prose last.
  /// A type this build does not recognize is grouped last, under its own
  /// raw type name, rather than dropped.
  public var groups: [SearchGroup] {
    let order = ["table", "metric", "glossary", "plugin", "knowledge", "chunk"]
    var byKey: [String: [SearchResultRow]] = [:]
    var extraOrder: [String] = []
    for row in results {
      if byKey[row.groupKey] == nil, !order.contains(row.groupKey) {
        extraOrder.append(row.groupKey)
      }
      byKey[row.groupKey, default: []].append(row)
    }
    return (order + extraOrder).compactMap { key in
      guard let rows = byKey[key], !rows.isEmpty else { return nil }
      return SearchGroup(key: key, label: SearchResponse.groupLabel(for: key), results: rows)
    }
  }

  static func groupLabel(for type: String) -> String {
    switch type {
    case "table": Vocabulary.searchGroupTable
    case "metric": Vocabulary.searchGroupMetric
    case "glossary": Vocabulary.searchGroupGlossary
    case "plugin": Vocabulary.searchGroupPlugin
    case "knowledge": Vocabulary.searchGroupKnowledge
    case "chunk": Vocabulary.searchGroupChunk
    default: type
    }
  }
}
