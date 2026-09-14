import Foundation

/// Splits a byte stream into `\n`-terminated lines.
///
/// Framing happens on bytes and decoding to UTF-8 happens *after* the split,
/// so a multi-byte character cut across two `read` chunks is never corrupted.
/// `scanned` remembers how far the buffer has already been searched, which is
/// what keeps a 60 MiB `SESSION` line arriving in 64 KiB chunks linear instead
/// of quadratic.
public struct ChatLineFramer {
  private static let newline: UInt8 = 0x0A

  private var pending = Data()
  private var scanned = 0

  public var pendingByteCount: Int { pending.count }

  public init() {}

  /// Appends `chunk` and returns every line it completed, delimiter stripped.
  public mutating func append(_ chunk: Data) -> [Data] {
    guard !chunk.isEmpty else { return [] }
    pending.append(chunk)

    var lines: [Data] = []
    var lineStart = 0
    var index = scanned
    let count = pending.count

    while index < count {
      if pending[index] == Self.newline {
        lines.append(pending.subdata(in: lineStart..<index))
        lineStart = index + 1
      }
      index += 1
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
}
