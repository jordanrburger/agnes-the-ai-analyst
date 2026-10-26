import AgnesCore
import Foundation

public struct StandingInstruction: Identifiable, Equatable, Sendable {
  public let id: String
  public var text: String
  public var revisionID: String?
  public var shared: Bool
  public var updatedAt: String?

  public init(id: String, text: String, revisionID: String? = nil, shared: Bool = false, updatedAt: String? = nil) {
    self.id = id
    self.text = text
    self.revisionID = revisionID
    self.shared = shared
    self.updatedAt = updatedAt
  }

  static func decode(_ value: JSONValue) -> StandingInstruction? {
    guard let id = value["id"]?.stringValue, let text = value["text"]?.stringValue else { return nil }
    return StandingInstruction(
      id: id, text: text, revisionID: value["revision_id"]?.stringValue,
      shared: value["shared"]?.boolValue ?? false, updatedAt: value["updated_at"]?.stringValue)
  }
}

public struct StandingInstructionList: Equatable, Sendable {
  public var items: [StandingInstruction]
  public var sharedWithYou: [StandingInstruction]
  public var count: Int?
  public var maxCount: Int?

  public init(
    items: [StandingInstruction], sharedWithYou: [StandingInstruction] = [], count: Int? = nil,
    maxCount: Int? = nil
  ) {
    self.items = items
    self.sharedWithYou = sharedWithYou
    self.count = count
    self.maxCount = maxCount
  }

  public var isFull: Bool {
    guard let maxCount else { return false }
    return (count ?? items.count) >= maxCount
  }

  static func decode(_ value: JSONValue) -> StandingInstructionList {
    StandingInstructionList(
      items: (value["data"]?.arrayValue ?? []).compactMap(StandingInstruction.decode),
      sharedWithYou: (value["shared_with_you"]?.arrayValue ?? []).compactMap(
        StandingInstruction.decode),
      count: value["limits"]?["count"]?.intValue,
      maxCount: value["limits"]?["max_count"]?.intValue)
  }
}

public struct StandingInstructionChange: Equatable, Sendable {
  public let instructionID: String
  public let revisionID: String
}
