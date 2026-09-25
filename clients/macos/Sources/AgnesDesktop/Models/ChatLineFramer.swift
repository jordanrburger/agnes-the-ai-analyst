import Foundation

/// Memory bounds on one `agnes chat --jsonl` child's stdout.
///
/// The CLI caps what it *reads* (`stdin_line_bytes`, 1 MiB) but has no cap on
/// a line it *writes*. What bounds a stdout line is the sum of its own
/// per-field caps (`LIMITS` in `cli/commands/chat_jsonl.py`, also announced in
/// `HELLO.limits`): an `EVENT` is at most `event_payload_bytes` (4 MiB) of
/// JSON, and the largest legitimate record — `SESSION`, or a `history`
/// `OP_RESULT` — carries at most `history_messages` (200) messages of at most
/// `message_content_bytes` (256 KiB) of content each, i.e. ~50 MiB before
/// JSON escaping. The CLI writes with `ensure_ascii=False`, so only quotes,
/// backslashes and control characters grow when escaped.
///
/// `maxFrameBytes` is 128 MiB: 2.5x that content budget, headroom for
/// escaping and the uncapped per-message metadata, while still turning a
/// runaway child (an unterminated line that never ends) into a clear failure
/// instead of unbounded memory. `maxBacklogBytes` bounds everything read from
/// the pipe but not yet taken by the consumer; it is two maximum frames so
/// one legitimate worst-case record can always sit in the queue behind
/// another. Past either bound the connection fails loudly
/// (`ChatTransportError`) — records are never silently truncated or skipped.
public struct ChatStdoutLimits: Sendable, Equatable {
  public let maxFrameBytes: Int
  public let maxBacklogBytes: Int

  public init(maxFrameBytes: Int, maxBacklogBytes: Int) {
    precondition(maxBacklogBytes >= maxFrameBytes, "the backlog must hold at least one full frame")
    self.maxFrameBytes = maxFrameBytes
    self.maxBacklogBytes = maxBacklogBytes
  }

  public static let standard = ChatStdoutLimits(
    maxFrameBytes: 128 * 1_024 * 1_024,
    maxBacklogBytes: 256 * 1_024 * 1_024
  )
}

/// Splits a byte stream into `\n`-terminated lines.
///
/// Framing happens on bytes and decoding to UTF-8 happens *after* the split,
/// so a multi-byte character cut across two `read` chunks is never corrupted.
/// `scanned` remembers how far the buffer has already been searched, which is
/// what keeps a 60 MiB `SESSION` line arriving in 64 KiB chunks linear instead
/// of quadratic.
///
/// A line longer than `maxLineBytes` — terminated, or still unterminated and
/// already past the cap — trips `overflow`. From then on the framer delivers
/// nothing and buffers nothing: the caller must fail the connection, since a
/// stream with a hole in it can no longer be trusted.
public struct ChatLineFramer {
  public struct FrameTooLarge: Error, Equatable, Sendable {
    public let bytes: Int
    public let limit: Int
  }

  private static let newline: UInt8 = 0x0A

  public let maxLineBytes: Int
  public private(set) var overflow: FrameTooLarge?
  private var pending = Data()
  private var scanned = 0

  public var pendingByteCount: Int { pending.count }

  public init(maxLineBytes: Int = ChatStdoutLimits.standard.maxFrameBytes) {
    self.maxLineBytes = maxLineBytes
  }

  /// Appends `chunk` and returns every line it completed, delimiter stripped.
  /// On overflow it returns only the lines completed *before* the oversized
  /// one, and sets `overflow`.
  public mutating func append(_ chunk: Data) -> [Data] {
    guard overflow == nil, !chunk.isEmpty else { return [] }
    pending.append(chunk)

    var lines: [Data] = []
    var lineStart = 0
    var index = scanned
    let count = pending.count

    while index < count {
      if pending[index] == Self.newline {
        let length = index - lineStart
        if length > maxLineBytes {
          trip(bytes: length)
          return lines
        }
        lines.append(pending.subdata(in: lineStart..<index))
        lineStart = index + 1
      }
      index += 1
    }

    let unterminated = count - lineStart
    if unterminated > maxLineBytes {
      trip(bytes: unterminated)
      return lines
    }

    if lineStart > 0 {
      // `subdata` returns a fresh, zero-based buffer, which is what lets the
      // integer indexing above stay valid on the next call.
      pending = pending.subdata(in: lineStart..<count)
      scanned = pending.count
    } else {
      scanned = count
    }
    return lines
  }

  /// Drops the trailing unterminated fragment and reports its size.
  ///
  /// A partial line means the child died mid-write (the hard shutdown deadline
  /// won, or it crashed). The protocol's client obligations say never to parse
  /// it — resolve outstanding commands from process exit instead.
  @discardableResult
  public mutating func discardPartial() -> Int {
    let dropped = pending.count
    pending.removeAll(keepingCapacity: false)
    scanned = 0
    return dropped
  }

  private mutating func trip(bytes: Int) {
    overflow = FrameTooLarge(bytes: bytes, limit: maxLineBytes)
    discardPartial()
  }
}
