import Foundation

/// An arbitrary JSON payload the client must carry without understanding it.
///
/// The protocol is additive by contract: unknown fields on a known record and
/// whole unknown record types must survive round-tripping into the inspector.
/// `[String: Any]` cannot — it is neither `Equatable` nor `Sendable`, which is
/// exactly what a record enum crossing an actor boundary needs.
public enum JSONValue: Equatable, Sendable, Codable {
  case null
  case bool(Bool)
  case number(Double)
  case string(String)
  case array([JSONValue])
  case object([String: JSONValue])

  public init(from decoder: Decoder) throws {
    let container = try decoder.singleValueContainer()
    if container.decodeNil() {
      self = .null
    } else if let value = try? container.decode(Bool.self) {
      self = .bool(value)
    } else if let value = try? container.decode(Double.self) {
      self = .number(value)
    } else if let value = try? container.decode(String.self) {
      self = .string(value)
    } else if let value = try? container.decode([JSONValue].self) {
      self = .array(value)
    } else if let value = try? container.decode([String: JSONValue].self) {
      self = .object(value)
    } else {
      throw DecodingError.dataCorruptedError(in: container, debugDescription: "unsupported JSON value")
    }
  }

  public func encode(to encoder: Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .null: try container.encodeNil()
    case .bool(let value): try container.encode(value)
    case .number(let value): try container.encode(value)
    case .string(let value): try container.encode(value)
    case .array(let value): try container.encode(value)
    case .object(let value): try container.encode(value)
    }
  }

  public var isNull: Bool { self == .null }

  public var stringValue: String? {
    guard case .string(let value) = self else { return nil }
    return value
  }

  public var boolValue: Bool? {
    guard case .bool(let value) = self else { return nil }
    return value
  }

  /// A whole number only. `1.5` is not an `Int` and must not silently become one.
  public var intValue: Int? {
    guard case .number(let value) = self,
      value.rounded() == value,
      value.magnitude <= 9_007_199_254_740_992
    else { return nil }
    return Int(value)
  }

  public var doubleValue: Double? {
    guard case .number(let value) = self else { return nil }
    return value
  }

  public var arrayValue: [JSONValue]? {
    guard case .array(let value) = self else { return nil }
    return value
  }

  public var objectValue: [String: JSONValue]? {
    guard case .object(let value) = self else { return nil }
    return value
  }

  public subscript(key: String) -> JSONValue? { objectValue?[key] }

  /// Stable, human-readable JSON for the inspector. Computed lazily by the
  /// caller — a record's raw payload is never pretty-printed on arrival.
  public var prettyPrinted: String {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    guard let data = try? encoder.encode(self) else { return String(describing: self) }
    return String(decoding: data, as: UTF8.self)
  }

  /// UTF-8 byte size of the compact encoding, for the retained-bytes counter.
  public var encodedByteCount: Int {
    (try? JSONEncoder().encode(self).count) ?? 0
  }
}
