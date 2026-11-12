import Foundation

public struct TranscriptEffects: Equatable, Sendable {
  public var openedCards: [InteractiveCard] = []
  public var settledCardRequestIDs: [String] = []
  public var retiredCardRequestIDs: [String] = []

  public init() {}

  public var closedCardRequestIDs: [String] { settledCardRequestIDs + retiredCardRequestIDs }
}

extension TranscriptItem {
  public static func cardItemID(_ requestID: String) -> String { "card-\(requestID)" }

  public static func activityID() -> String { "activity-\(UUID().uuidString)" }

  public static func activity(text: String, raw: JSONValue?, role: String = "system")
    -> TranscriptItem
  {
    TranscriptItem(id: activityID(), kind: .activity, role: role, text: text, raw: raw)
  }
}

extension Array where Element == TranscriptItem {
  public func card(requestID: String) -> InteractiveCard? {
    first { $0.id == TranscriptItem.cardItemID(requestID) }?.card
  }

  public mutating func updateCard(requestID: String, _ body: (inout InteractiveCard) -> Void) {
    guard let index = firstIndex(where: { $0.id == TranscriptItem.cardItemID(requestID) }),
      var card = self[index].card
    else { return }
    body(&card)
    self[index].card = card
    self[index].revision += 1
  }

  public mutating func retireOutstandingCards(turnOpID: String?) -> [String] {
    let outstanding = compactMap(\.card).filter { card in
      card.phase.isOutstanding
        && (turnOpID == nil || card.turnOpID == nil || card.turnOpID == turnOpID)
    }
    for card in outstanding {
      updateCard(requestID: card.requestID) { $0.phase = .retired }
    }
    return outstanding.map(\.requestID)
  }

  public mutating func appendTags(_ tags: [String], toItemID id: String) {
    guard !tags.isEmpty, let index = firstIndex(where: { $0.id == id }) else { return }
    self[index].tags.append(contentsOf: tags)
  }

  public mutating func markPersisted(itemID id: String) {
    guard let index = firstIndex(where: { $0.id == id }) else { return }
    self[index].isPersisted = true
    self[index].isUnconfirmed = false
  }
}

public struct TranscriptReducer: Equatable, Sendable {
  public private(set) var openAgentItemID: String?
  public private(set) var turnAgentItemID: String?
  public private(set) var sealedAgentItemIDs: [String] = []
  private var bufferedText: [String: String] = [:]

  public init() {}

  public var hasBufferedText: Bool { !bufferedText.isEmpty }

  public mutating func reset() {
    openAgentItemID = nil
    turnAgentItemID = nil
    sealedAgentItemIDs = []
    bufferedText = [:]
  }

  public mutating func beginTurn() {
    turnAgentItemID = nil
    sealedAgentItemIDs = []
  }

  public mutating func openAgentItemIfNeeded() -> TranscriptItem? {
    guard openAgentItemID == nil else { return nil }
    let id = "agent-\(UUID().uuidString)"
    openAgentItemID = id
    turnAgentItemID = id
    return TranscriptItem(id: id, kind: .agent, role: "assistant", text: "", isOpen: true)
  }

  public mutating func bufferDelta(_ delta: String) {
    guard !delta.isEmpty, let openID = openAgentItemID else { return }
    bufferedText[openID, default: ""] += delta
  }

  public mutating func appendDelta(_ delta: String, to items: inout [TranscriptItem]) {
    guard !delta.isEmpty else { return }
    if let item = openAgentItemIfNeeded() { items.append(item) }
    bufferDelta(delta)
  }

  public mutating func flushBufferedText(into items: inout [TranscriptItem]) {
    guard !bufferedText.isEmpty else { return }
    let pending = bufferedText
    bufferedText = [:]
    for (id, text) in pending {
      guard let index = items.firstIndex(where: { $0.id == id }) else { continue }
      items[index].text += text
      items[index].byteCount = items[index].text.utf8.count
      items[index].revision += 1
    }
  }

  public mutating func closeOpenItem(
    replacingWith content: String?, tags: [String], items: inout [TranscriptItem]
  ) {
    flushBufferedText(into: &items)
    guard let openID = openAgentItemID else {
      if let content, !content.isEmpty {
        let id = "agent-\(UUID().uuidString)"
        turnAgentItemID = id
        let parsed = NextActionsTrailer.parse(content)
        items.append(
          TranscriptItem(
            id: id, kind: .agent, role: "assistant", text: parsed.text,
            actions: parsed.actions, isOpen: false, tags: tags))
      }
      return
    }
    if let index = items.firstIndex(where: { $0.id == openID }) {
      if let content { items[index].text = content }
      let parsed = NextActionsTrailer.parse(items[index].text)
      items[index].text = parsed.text
      items[index].actions = parsed.actions
      items[index].tags.append(contentsOf: tags)
      items[index].isOpen = false
      items[index].revision += 1
    }
    openAgentItemID = nil
  }

  public mutating func interruptTurn(
    opID: String, tags: [String], items: inout [TranscriptItem]
  ) {
    closeOpenItem(replacingWith: nil, tags: tags, items: &items)
    items.appendTags(tags, toItemID: opID)
  }

  public mutating func finishTurn(
    opID: String, tags: [String], markPersisted: Bool, items: inout [TranscriptItem]
  ) -> TranscriptEffects {
    if openAgentItemID != nil {
      closeOpenItem(replacingWith: nil, tags: tags, items: &items)
    } else if let agentItemID = turnAgentItemID {
      items.appendTags(tags, toItemID: agentItemID)
    }
    items.appendTags(tags, toItemID: opID)
    if markPersisted {
      items.markPersisted(itemID: opID)
      if let agentItemID = turnAgentItemID { items.markPersisted(itemID: agentItemID) }
      for sealedID in sealedAgentItemIDs { items.markPersisted(itemID: sealedID) }
    }
    var effects = TranscriptEffects()
    effects.retiredCardRequestIDs = items.retireOutstandingCards(turnOpID: opID)
    turnAgentItemID = nil
    sealedAgentItemIDs = []
    return effects
  }

  public mutating func apply(
    _ event: AGUIEvent, opID: String?, raw: JSONValue, to items: inout [TranscriptItem]
  ) -> TranscriptEffects {
    var effects = TranscriptEffects()
    switch event {
    case .runStarted:
      break
    case .textDelta(let delta):
      appendDelta(delta, to: &items)
    case .textEnd(let content):
      let sealedTexts = sealedAgentItemIDs.compactMap { id in
        items.first { $0.id == id }?.text
      }
      let unsealed = Self.removingSealedPrefix(content, sealed: sealedTexts)
      closeOpenItem(replacingWith: unsealed.isEmpty ? nil : unsealed, tags: [], items: &items)
    case .toolCallStart(let name, let args):
      items.append(.activity(text: name, raw: args ?? raw, role: ToolSteps.callRole))
    case .toolCallEnd(let result):
      items.append(.activity(text: "Tool result", raw: result ?? raw, role: ToolSteps.resultRole))
    case .runFinished:
      effects.retiredCardRequestIDs = items.retireOutstandingCards(turnOpID: opID)
    case .runError(let message, let code):
      let activity = TranscriptItem.activity(
        text: "Run error: \(message)\(code.map { " (\($0))" } ?? "")", raw: raw)
      if let requestID = (raw["event"] ?? raw)["request_id"]?.stringValue, !requestID.isEmpty {
        if let cardEvent = InteractiveCardDecoder.decode(type: "RUN_ERROR", raw: raw, turnOpID: opID) {
          Self.applyCardEvent(cardEvent, to: &items, effects: &effects)
        }
        items.append(activity)
        break
      }
      effects.retiredCardRequestIDs = items.retireOutstandingCards(turnOpID: opID)
      items.append(activity)
    case .truncated(let type, let bytes):
      items.append(.activity(text: "\(type) payload dropped (\(bytes) bytes)", raw: raw))
    case .other(let type, _):
      if let cardEvent = InteractiveCardDecoder.decode(type: type, raw: raw, turnOpID: opID) {
        if case .request = cardEvent, let openID = openAgentItemID {
          sealedAgentItemIDs.append(openID)
          closeOpenItem(replacingWith: nil, tags: [], items: &items)
        }
        Self.applyCardEvent(cardEvent, to: &items, effects: &effects)
      } else {
        items.append(.activity(text: "Event: \(type)", raw: raw))
      }
    }
    return effects
  }

  private static func applyCardEvent(
    _ event: InteractiveCardEvent, to items: inout [TranscriptItem], effects: inout TranscriptEffects
  ) {
    switch event {
    case .request(let card):
      let id = TranscriptItem.cardItemID(card.requestID)
      guard !items.contains(where: { $0.id == id }) else { return }
      items.append(TranscriptItem(id: id, kind: .card, role: "system", text: "", card: card))
      effects.openedCards.append(card)
    case .resolved(let requestID, let decision, let answers):
      effects.settledCardRequestIDs.append(requestID)
      items.updateCard(requestID: requestID) {
        $0.phase = .resolved(decision: decision, answers: answers)
        $0.notice = nil
      }
    case .deliveryFailed(let requestID):
      effects.settledCardRequestIDs.append(requestID)
      items.updateCard(requestID: requestID) {
        $0.phase = .deliveryFailed
        $0.notice = nil
      }
    }
  }

  static func removingSealedPrefix(_ content: String, sealed: [String]) -> String {
    guard !sealed.isEmpty else { return content }
    var rest = Substring(content)
    for segment in sealed {
      let piece = segment.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !piece.isEmpty else { continue }
      let trimmed = rest.drop(while: \.isWhitespace)
      guard trimmed.hasPrefix(piece) else { return content }
      rest = trimmed.dropFirst(piece.count)
    }
    return String(rest.drop(while: \.isWhitespace))
  }
}
