import Foundation

/// Markdown blocks per (message id, content revision), parsed off the main
/// actor. A 30 Hz publish rate bounds how often the UI redraws; it does not
/// bound how expensive one parse is, which is what this cache exists for.
///
/// `internal`, not `public` (round 1, Minor 2): nothing outside this module
/// consumes this type or the ones it returns, so the earlier `public` was
/// only a side effect of a compiler error, not a decision.
actor ChatMarkdownCache {
  /// Caps memory: a parsed block tree can be larger than its source text
  /// (tables, code blocks especially). Oldest-inserted evicts first: simpler
  /// than true LRU, and enough for a screen that shows one conversation's
  /// transcript at a time. (Final review, Minor 6: the earlier per-id
  /// `forget(id:)` was dead code with no caller since `retainOnly(_:)`
  /// replaced it in round 1 — removed.)
  static let maxEntries = 512

  private var cache: [String: (revision: Int, blocks: [AgentMarkdownBlock])] = [:]
  /// Insertion order of the keys in `cache`, oldest first — the eviction
  /// queue for the entry-count cap.
  private var insertionOrder: [String] = []
  private var parses = 0

  init() {}

  func blocks(id: String, revision: Int, text: String) -> [AgentMarkdownBlock] {
    if let cached = cache[id], cached.revision == revision { return cached.blocks }
    parses += 1
    let blocks = AgentMarkdownParser.parse(text)
    if cache[id] == nil {
      insertionOrder.append(id)
      if insertionOrder.count > Self.maxEntries {
        let evicted = insertionOrder.removeFirst()
        cache[evicted] = nil
      }
    }
    cache[id] = (revision, blocks)
    return blocks
  }

  /// Drops every cached entry whose id is not in `visibleIDs` — called by the
  /// transcript when the visible conversation's item list changes (a
  /// conversation switch, or a teardown that settles/clears items), so the
  /// cache does not go on holding parsed blocks for a conversation the
  /// screen no longer shows (round 1, Important 2 ruling).
  func retainOnly(_ visibleIDs: Set<String>) {
    guard !cache.isEmpty else { return }
    insertionOrder.removeAll { id in
      guard !visibleIDs.contains(id) else { return false }
      cache[id] = nil
      return true
    }
  }

  /// Test seam.
  func parseCount() -> Int { parses }

  /// Test seam: how many distinct message ids the cache currently holds.
  func entryCount() -> Int { cache.count }
}

enum ChatRenderPolicy {
  /// Above this, a still-streaming message renders as plain text and is parsed
  /// once when it closes. Re-parsing a 100 KiB answer 30 times a second is the
  /// failure mode this avoids.
  static let plainTextThresholdBytes = 32 * 1_024

  static func rendersAsPlainText(isStreaming: Bool, byteCount: Int) -> Bool {
    isStreaming && byteCount > plainTextThresholdBytes
  }
}

/// Caps transcript snapshot publication at 30 Hz.
struct TranscriptPublishThrottle {
  static let interval: TimeInterval = 1.0 / 30.0

  private var last: Date?

  init() {}

  mutating func shouldPublish(now: Date = Date()) -> Bool {
    guard let last else {
      self.last = now
      return true
    }
    guard now.timeIntervalSince(last) >= Self.interval else { return false }
    self.last = now
    return true
  }

  /// Records a publish that happened outside `shouldPublish`'s own
  /// synchronous branch — the timer-driven flush in `ChatModel.appendDelta`
  /// bypasses `shouldPublish` entirely, and without this the throttle's
  /// notion of "last publish" goes stale, letting the very next delta publish
  /// again immediately and doubling the effective rate to ~60 Hz (round 1,
  /// Minor 3).
  mutating func markPublished(now: Date = Date()) {
    self.last = now
  }
}

/// The named tag vocabulary `ChatModel` attaches to a `TranscriptItem` and the
/// chat views render as capsules. Every call site that appends or compares one
/// of these strings goes through this enum instead of spelling it out by hand
/// (carried over from Task 5 Minor 4: no string literals for tags).
enum TranscriptTag {
  /// `TURN_END.stream_complete == false`: the answer may not be the whole one.
  static let possiblyIncomplete = "possibly incomplete"
  /// Applied by `reconcileDisconnection` when a turn was in flight.
  static let cancelledLocally = "cancelled_locally"
  /// Paired with `cancelledLocally`: whether the remote side actually stopped
  /// is unknown from here.
  static let unknown = "unknown"
  /// The connection dropped without a `CLI_EXIT` record to explain why.
  static let interruptedNoCLIExit = "interrupted (no CLI_EXIT)"
  /// The malformed-record watchdog gave up waiting for a usable record.
  static let interruptedMalformedRecord = "interrupted (malformed record)"

  /// `TURN_END.dropped_records > 0`.
  static func recordsDropped(_ count: Int) -> String { "\(count) records dropped" }

  /// The human-facing text for a tag capsule — most tags already read fine
  /// verbatim, but a couple are wire identifiers (round 1, Minor 7): the
  /// stored value stays the wire form (tests and other tags compare against
  /// it), only the rendered text changes.
  static func displayName(for tag: String) -> String {
    switch tag {
    case cancelledLocally: "cancelled locally"
    case unknown: "remote state unknown"
    default: tag
    }
  }
}

/// One short, named reason per `canSend`/`canIssueCommand` gate — shown under
/// a disabled Send button and as its `.help()` text (round 1, Important 5).
/// No inline literals at the call site: `ChatModel.sendBlockedReason` returns
/// one of these constants, never a string it assembles itself.
enum SendBlockedReason {
  static let notConnected = Vocabulary.desktopSendBlockedNotConnected
  static let sessionNotReady = Vocabulary.desktopSendBlockedSessionNotReady
  static let fatal = Vocabulary.desktopSendBlockedFatal
  static let readOnly = Vocabulary.desktopSendBlockedReadOnly
  static let uncertain = Vocabulary.desktopSendBlockedUncertain
  static let turnRunning = Vocabulary.desktopSendBlockedTurnRunning
  static let cancelPending = Vocabulary.desktopSendBlockedCancelPending
  static let uploadPending = Vocabulary.desktopSendBlockedUploadPending
  static let emptyDraft = Vocabulary.desktopSendBlockedEmptyDraft
}

/// Why a "Suggested for you" chip in the empty state cannot be tapped right
/// now (Task 7 fix round 1, Critical 1's ruling) — the same "named constant,
/// never an inline literal" discipline as `SendBlockedReason`.
///
/// Deferred wave, B5: both strings now come from the catalog
/// (`chat.gate_starting_conversation` / `chat.gate_no_default_agent`, both
/// `desktop_only` — no web equivalent exists for either) instead of being
/// literals declared here, so `VocabularyTests`'s literal scan can see them.
enum ChatGateReason {
  static let startingConversation = Vocabulary.chatGateStartingConversation
  static let noDefaultAgent = Vocabulary.chatGateNoDefaultAgent
}
