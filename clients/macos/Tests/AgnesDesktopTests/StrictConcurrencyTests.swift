import Darwin
import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

/// The single slow test in this suite (~35-75 s, load-dependent): it compiles
/// the package from scratch in a throwaway scratch directory, because an
/// incremental build does not re-emit warnings for unchanged files. Set
/// `AGNES_SKIP_SLOW_TESTS=1` to skip it during local inner-loop iteration;
/// CI always runs it.
final class StrictConcurrencyTests: XCTestCase {

  /// Upper bound on the from-scratch build. A hung `swift build` subprocess
  /// must not wedge the suite; on expiry the process (and its process group,
  /// so a stuck `swift-frontend` grandchild dies too) is killed and the test
  /// fails with a message naming the timeout rather than a bare non-zero
  /// exit status.
  private static let buildTimeoutSeconds: TimeInterval = 180

  /// Grace period between SIGTERM and SIGKILL when the timeout fires.
  private static let terminationGraceSeconds: TimeInterval = 2

  /// Files added by the chat work (Tasks 1-8). These must compile
  /// warning-free under `-strict-concurrency=complete`.
  ///
  /// `Sources/ChatFakeChild/main.swift` was also added by this plan but is
  /// deliberately absent here: it lives in a different target that the
  /// `--target AgnesDesktop` build below never compiles.
  private static let strictFiles = [
    "AgnesCore/Models/JSONValue.swift",
    "AgnesDesktop/Models/ChatRecords.swift",
    "AgnesDesktop/Models/ChatLineFramer.swift",
    "AgnesCore/Models/NextActionsTrailer.swift",
    "AgnesDesktop/Models/ChatConversation.swift",
    "AgnesCore/Models/ChatUpload.swift",
    "AgnesDesktop/Models/ChatRendering.swift",
    "AgnesDesktop/Services/ChatSessionRunning.swift",
    "AgnesDesktop/Services/ChatSessionRunner.swift",
    "AgnesDesktop/Services/ChatSessionController.swift",
    "AgnesDesktop/ViewModels/ChatModel.swift",
    "AgnesDesktop/ViewModels/ChatModelDirectory.swift",
    "AgnesDesktop/ViewModels/TerminationCoordinator.swift",
    "AgnesDesktop/Views/ChatView.swift",
    "AgnesDesktop/Views/ChatTranscriptView.swift",
    "AgnesDesktop/Views/ChatComposerView.swift",
    "AgnesDesktop/Views/ChatInspectorView.swift",
    "AgnesDesktop/Views/InspectorComponents.swift",
    "AgnesCore/Generated/Vocabulary.swift",
    "AgnesCore/Models/VocabularyAliases.swift",
    "AgnesDesktop/Models/LibraryModels.swift",
    "AgnesDesktop/Models/AccountModels.swift",
    "AgnesDesktop/Models/SearchModels.swift",
    "AgnesDesktop/Models/AgentCardModels.swift",
    "AgnesDesktop/Models/ConversationCommandModels.swift",
    "AgnesDesktop/Models/ChatSuggestion.swift",
    "AgnesCore/Models/ConversationTimeFormatting.swift",
    "AgnesDesktop/Services/CLIRequirements.swift",
    "AgnesDesktop/Services/WebLinkOpener.swift",
    "AgnesDesktop/ViewModels/AccountModel.swift",
    "AgnesDesktop/ViewModels/LibraryBrowseModel.swift",
    "AgnesDesktop/ViewModels/AgentsBrowseModel.swift",
    "AgnesDesktop/ViewModels/ChatsBrowseModel.swift",
    "AgnesDesktop/ViewModels/ChatDashboardModel.swift",
    "AgnesDesktop/ViewModels/RefreshCoordinator.swift",
    "AgnesDesktop/Views/RailView.swift",
    "AgnesDesktop/Views/UserMenuView.swift",
    "AgnesDesktop/Views/SearchPopoverView.swift",
    "AgnesDesktop/Views/LibraryView.swift",
    "AgnesDesktop/Views/LibraryDetailSheet.swift",
    "AgnesDesktop/Views/AgentsView.swift",
    "AgnesDesktop/Views/ChatsView.swift",
    "AgnesDesktop/Views/ChatEmptyStateView.swift",
    "AgnesDesktop/Views/ChatFilesDrawerView.swift",
    "AgnesDesktop/Views/DesktopSettingsView.swift",
    "AgnesDesktop/Views/SignedOutView.swift",
  ]

  /// Every other file under `Sources/AgnesDesktop` as of this fix — i.e. the
  /// files this plan only modified (never added). They predate the plan's
  /// concurrency discipline and may still legitimately warn.
  ///
  /// `strictFiles` alone is an allowlist that can go quietly vacuous two ways
  /// — a listed file gets renamed (its filter then matches nothing and the
  /// loop below passes trivially), or a LATER task adds a new file under
  /// `Sources/AgnesDesktop` and nobody remembers to add it here. Two changes
  /// close both holes: `testStrictFilesStillExist` fails loudly on the first
  /// case, and inverting the warning scan below — every warning under
  /// `Sources/AgnesDesktop` is an offender UNLESS its file is in this
  /// exclusion list — closes the second, because a brand new file (in neither
  /// list) is covered by default rather than only once someone remembers to
  /// edit `strictFiles`.
  private static let allowedWarningFiles: Set<String> = [
    "AgnesDesktop/AgnesDesktopApp.swift",
    "AgnesCore/Models/AgentMarkdown.swift",
    "AgnesDesktop/Models/AgentRun.swift",
    "AgnesDesktop/Services/ExecutableLocator.swift",
    "AgnesDesktop/Services/SystemAgnesCLIProcessRunner.swift",
    "AgnesDesktop/Views/AgentMarkdownView.swift",
    "AgnesDesktop/Views/ChatWorkspaceView.swift",
  ]

  /// The compiler flag `.enableExperimentalFeature("StrictConcurrency")` in
  /// `Package.swift` is expected to produce on the command line.
  private static let expectedCompilerFlag = "-enable-experimental-feature StrictConcurrency"

  private static var sourcesDirectory: URL {
    ChatFixture.repositoryRoot
      .appendingPathComponent("clients/macos/Sources")
  }

  /// Guards against a `strictFiles` entry surviving a rename — without
  /// this, the warning filter for the old path would simply match zero
  /// lines and the ratchet would pass vacuously on exactly the file it was
  /// supposed to be protecting.
  func testStrictFilesStillExist() {
    for file in Self.strictFiles {
      let path = Self.sourcesDirectory.appendingPathComponent(file).path
      XCTAssertTrue(
        FileManager.default.fileExists(atPath: path),
        "strictFiles entry \(file) no longer exists at that path — it was likely "
          + "renamed or moved; update StrictConcurrencyTests.strictFiles")
    }
  }

  func testTheNewChatFilesCompileWithoutConcurrencyWarnings() throws {
    if ProcessInfo.processInfo.environment["AGNES_SKIP_SLOW_TESTS"] == "1" {
      throw XCTSkip("AGNES_SKIP_SLOW_TESTS=1 set; skipping the from-scratch strict-concurrency build")
    }

    let packagePath = ChatFixture.repositoryRoot.appendingPathComponent("clients/macos")
    let scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-strict-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: scratch) }

    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    process.arguments = [
      "swift", "build",
      "-v",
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
    // Move the child into its own process group so a timeout can signal the
    // whole group (the swift driver AND any swift-frontend it has spawned),
    // not just the driver pid — a lone SIGTERM to the driver can leave a
    // stuck frontend process (and this scratch directory) behind.
    let pid = process.processIdentifier
    // Task 9 deferred Minor: `setpgid(pid, pid)` here always failed EACCES,
    // silently discarded — by the time `process.run()` returns, the child
    // has already `exec()`ed, and POSIX refuses a process-group change on a
    // process past its own exec. `Process` places the child in its own new
    // process group itself, before `exec`, via `POSIX_SPAWN_SETPGROUP` —
    // assert that directly instead of a redundant, always-failing call.
    XCTAssertEqual(
      getpgid(pid), pid,
      "Process must place the child in its own process group for the group-kill below to reach it")

    var timedOut = false
    let timeoutWorkItem = DispatchWorkItem {
      guard process.isRunning else { return }
      timedOut = true
      kill(-pid, SIGTERM)
      Thread.sleep(forTimeInterval: Self.terminationGraceSeconds)
      if process.isRunning {
        kill(-pid, SIGKILL)
      }
    }
    DispatchQueue.global().asyncAfter(
      deadline: .now() + Self.buildTimeoutSeconds, execute: timeoutWorkItem)

    let output = String(
      decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    process.waitUntilExit()
    timeoutWorkItem.cancel()

    // A timeout and a genuine compile failure both used to land on the same
    // assertion message; distinguishing them saves a reader from combing
    // the build log to tell which happened.
    if timedOut {
      XCTFail("the from-scratch build did not finish within \(Self.buildTimeoutSeconds)s")
      return
    }
    XCTAssertEqual(
      process.terminationStatus, 0,
      "the package must build:\n\(output)")

    // A passing ratchet is indistinguishable from one whose diagnostic
    // silently stopped being active (an experimental feature name can be
    // renamed or promoted by a future toolchain). Assert the flag the
    // ratchet depends on was actually passed to the compiler.
    XCTAssertTrue(
      output.contains(Self.expectedCompilerFlag),
      "expected the compiler invocation to include '\(Self.expectedCompilerFlag)' — "
        + "the StrictConcurrency setting in Package.swift may have stopped taking effect"
    )

    // Scan every warning under Sources/AgnesDesktop and treat all but the
    // explicitly grandfathered pre-existing files (`allowedWarningFiles`) as
    // offenders, rather than only checking the hand-maintained `strictFiles`
    // allowlist. A file this plan added but forgot to list in `strictFiles` is
    // caught by this default instead of silently passing.
    let warnings = output
      .split(separator: "\n")
      .map(String.init)
      .filter { $0.contains(": warning:") }

    let sourcesMarker = "/Sources/"
    let strictModules = ["AgnesDesktop/", "AgnesCore/"]
    var offendersByFile: [String: [String]] = [:]
    for warning in warnings {
      guard let range = warning.range(of: sourcesMarker) else { continue }
      let afterMarker = warning[range.upperBound...]
      guard strictModules.contains(where: { afterMarker.hasPrefix($0) }),
        let colon = afterMarker.range(of: ":")
      else { continue }
      let file = String(afterMarker[afterMarker.startIndex..<colon.lowerBound])
      guard !Self.allowedWarningFiles.contains(file) else { continue }
      offendersByFile[file, default: []].append(warning)
    }

    XCTAssertTrue(
      offendersByFile.isEmpty,
      "files under Sources/AgnesDesktop and Sources/AgnesCore must compile warning-free under strict "
        + "concurrency unless listed in StrictConcurrencyTests.allowedWarningFiles:\n"
        + offendersByFile
        .sorted(by: { $0.key < $1.key })
        .map { "\($0.key):\n" + $0.value.joined(separator: "\n") }
        .joined(separator: "\n")
    )
  }
}
