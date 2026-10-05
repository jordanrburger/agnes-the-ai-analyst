import Foundation
import XCTest

@testable import AgnesDesktop

/// Loads a `.jsonl` fixture out of the test bundle.
enum ChatFixture {
  /// Recorded transcripts copied verbatim from `tests/fixtures/chat_jsonl/`.
  static let repoGoldenNames = [
    "approval_allow",
    "cancel_ack_first",
    "cancel_turn_end_first",
    "death_without_exit",
    "fatal_version_floor",
    "question_dismissed",
    "rejected_409",
    "success",
    "transport_uncertain",
    "validation_errors",
  ]

  /// Hand-authored fixtures (see `Fixtures/README.md`).
  static let handAuthoredNames = [
    "handauthored_history_truncated",
    "handauthored_history_content_truncated",
  ]

  static func data(_ name: String) throws -> Data {
    let url = try XCTUnwrap(
      Bundle.module.url(forResource: "Fixtures/\(name)", withExtension: "jsonl"),
      "fixture \(name).jsonl is missing from the test bundle"
    )
    return try Data(contentsOf: url)
  }

  static func lines(_ name: String) throws -> [Data] {
    var framer = ChatLineFramer()
    var lines = framer.append(try data(name))
    lines.removeAll(where: \.isEmpty)
    XCTAssertEqual(framer.pendingByteCount, 0, "fixture \(name) has no trailing newline")
    return lines
  }

  static func records(_ name: String) throws -> [ChatRecord] {
    try lines(name).map(ChatRecordDecoder.decode(line:))
  }

  /// The repository checkout this test source lives in.
  static var repositoryRoot: URL {
    URL(fileURLWithPath: #filePath)  // …/clients/macos/Tests/AgnesDesktopTests/ChatFixtureLoader.swift
      .deletingLastPathComponent()  // …/Tests/AgnesDesktopTests
      .deletingLastPathComponent()  // …/Tests
      .deletingLastPathComponent()  // …/clients/macos
      .deletingLastPathComponent()  // …/clients
      .deletingLastPathComponent()  // repository root
  }
}
