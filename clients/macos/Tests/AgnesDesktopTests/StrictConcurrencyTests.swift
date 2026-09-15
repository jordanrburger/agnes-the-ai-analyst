import Foundation
import XCTest

@testable import AgnesDesktop

/// The single slow test in this suite (~10-20 s): it compiles the package from
/// scratch in a throwaway scratch directory, because an incremental build does
/// not re-emit warnings for unchanged files.
final class StrictConcurrencyTests: XCTestCase {

  /// Upper bound on the from-scratch build. A hung `swift build` subprocess
  /// must not wedge the suite; if this fires, `process.terminationStatus`
  /// will be non-zero and the assertion below reports it.
  private static let buildTimeoutSeconds: TimeInterval = 180

  /// Files added by the chat work. These must compile warning-free under
  /// `-strict-concurrency=complete`; the pre-existing files may still warn.
  private static let strictFiles = [
    "Models/JSONValue.swift",
    "Models/ChatRecords.swift",
    "Models/ChatLineFramer.swift",
    "Models/NextActionsTrailer.swift",
    "Models/ChatConversation.swift",
    "Models/ChatUpload.swift",
    "Models/ChatRendering.swift",
    "Services/ChatSessionRunning.swift",
    "Services/ChatSessionRunner.swift",
    "Services/ChatSessionController.swift",
    "ViewModels/ChatModel.swift",
    "ViewModels/ChatModelDirectory.swift",
    "ViewModels/TerminationCoordinator.swift",
    "Views/ChatView.swift",
    "Views/ChatSidebarView.swift",
    "Views/ChatTranscriptView.swift",
    "Views/ChatComposerView.swift",
    "Views/ChatInspectorView.swift",
    "Views/InspectorComponents.swift",
  ]

  func testTheNewChatFilesCompileWithoutConcurrencyWarnings() throws {
    let packagePath = ChatFixture.repositoryRoot.appendingPathComponent("clients/macos")
    let scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-strict-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: scratch) }

    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    process.arguments = [
      "swift", "build",
      "--package-path", packagePath.path,
      "--scratch-path", scratch.path,
      "--target", "AgnesDesktop",
    ]
    // Inherit the parent environment rather than hardcoding a developer
    // directory: the swift-test-clt.sh runner exports DEVELOPER_DIR before
    // launching this test bundle, and this subprocess must see it too.
    process.environment = ProcessInfo.processInfo.environment

    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    try process.run()

    let timeoutWorkItem = DispatchWorkItem {
      if process.isRunning {
        process.terminate()
      }
    }
    DispatchQueue.global().asyncAfter(
      deadline: .now() + Self.buildTimeoutSeconds, execute: timeoutWorkItem)

    let output = String(
      decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    process.waitUntilExit()
    timeoutWorkItem.cancel()

    XCTAssertEqual(
      process.terminationStatus, 0,
      "the package must build within \(Self.buildTimeoutSeconds)s:\n\(output)")

    let warnings = output
      .split(separator: "\n")
      .map(String.init)
      .filter { $0.contains(": warning:") }

    for file in Self.strictFiles {
      let offenders = warnings.filter { $0.contains("/AgnesDesktop/\(file):") }
      XCTAssertTrue(
        offenders.isEmpty,
        "\(file) must compile warning-free under strict concurrency:\n"
          + offenders.joined(separator: "\n")
      )
    }
  }
}
