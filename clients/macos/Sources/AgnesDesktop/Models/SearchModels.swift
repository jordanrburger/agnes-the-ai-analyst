import Foundation

public struct SearchNativeTarget: Decodable, Equatable, Sendable {
  /// `library` today. An unknown destination falls back to the browser path.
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

  public static let empty = SearchOpen(native: nil, path: nil)
}

public struct SearchResult: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let title: String
  public let subtitle: String?
  public let open: SearchOpen

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = c.value(.id, default: "")
    title = c.value(.title, default: "")
    subtitle = try? c.decodeIfPresent(String.self, forKey: .subtitle)
    open = c.value(.open, default: .empty)
  }

  enum CodingKeys: String, CodingKey { case id, title, subtitle, open }
}

public struct SearchGroup: Decodable, Equatable, Sendable, Identifiable {
  public let key: String
  public let label: String
  public let results: [SearchResult]

  public var id: String { key }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    key = c.value(.key, default: "")
    label = c.value(.label, default: "")
    results = c.value(.results, default: [])
  }

  enum CodingKeys: String, CodingKey { case key, label, results }
}

public struct SearchResponse: Decodable, Equatable, Sendable {
  public let groups: [SearchGroup]

  public var isEmpty: Bool { groups.allSatisfy { $0.results.isEmpty } }
}
