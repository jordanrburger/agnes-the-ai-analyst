import Foundation

/// Markdown blocks per (message id, content revision), parsed off the main
/// actor. A 30 Hz publish rate bounds how often the UI redraws; it does not
/// bound how expensive one parse is, which is what this cache exists for.
public actor ChatMarkdownCache {
  private var cache: [String: (revision: Int, blocks: [AgentMarkdownBlock])] = [:]
  private var parses = 0

  public init() {}

  public func blocks(id: String, revision: Int, text: String) -> [AgentMarkdownBlock] {
    if let cached = cache[id], cached.revision == revision { return cached.blocks }
    parses += 1
    let blocks = AgentMarkdownParser.parse(text)
    cache[id] = (revision, blocks)
    return blocks
  }

  public func forget(id: String) { cache[id] = nil }

  /// Test seam.
  public func parseCount() -> Int { parses }
}

public enum ChatRenderPolicy {
  /// Above this, a still-streaming message renders as plain text and is parsed
  /// once when it closes. Re-parsing a 100 KiB answer 30 times a second is the
  /// failure mode this avoids.
  public static let plainTextThresholdBytes = 32 * 1_024

  public static func rendersAsPlainText(isStreaming: Bool, byteCount: Int) -> Bool {
    isStreaming && byteCount > plainTextThresholdBytes
  }
}

/// Caps transcript snapshot publication at 30 Hz.
public struct TranscriptPublishThrottle {
  public static let interval: TimeInterval = 1.0 / 30.0

  private var last: Date?

  public init() {}

  public mutating func shouldPublish(now: Date = Date()) -> Bool {
    guard let last else {
      self.last = now
      return true
    }
    guard now.timeIntervalSince(last) >= Self.interval else { return false }
    self.last = now
    return true
  }
}

/// The named tag vocabulary `ChatModel` attaches to a `TranscriptItem` and the
/// chat views render as capsules. Every call site that appends or compares one
/// of these strings goes through this enum instead of spelling it out by hand
/// (carried over from Task 5 Minor 4: no string literals for tags).
public enum TranscriptTag {
  /// `TURN_END.stream_complete == false`: the answer may not be the whole one.
  public static let possiblyIncomplete = "possibly incomplete"
  /// Applied by `reconcileDisconnection` when a turn was in flight.
  public static let cancelledLocally = "cancelled_locally"
  /// Paired with `cancelledLocally`: whether the remote side actually stopped
  /// is unknown from here.
  public static let unknown = "unknown"
  /// The connection dropped without a `CLI_EXIT` record to explain why.
  public static let interruptedNoCLIExit = "interrupted (no CLI_EXIT)"
  /// The malformed-record watchdog gave up waiting for a usable record.
  public static let interruptedMalformedRecord = "interrupted (malformed record)"

  /// `TURN_END.dropped_records > 0`.
  public static func recordsDropped(_ count: Int) -> String { "\(count) records dropped" }
}
