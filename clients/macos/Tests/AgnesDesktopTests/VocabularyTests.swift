import Foundation
import XCTest

@testable import AgnesDesktop

final class VocabularyTests: XCTestCase {
  private static var catalogURL: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("clients/shared/vocabulary.json")
  }

  private static var generatedURL: URL {
    ChatFixture.repositoryRoot
      .appendingPathComponent("clients/macos/Sources/AgnesDesktop/Generated/Vocabulary.swift")
  }

  /// Spec 4: "`Vocabulary.swift` is generated from the catalog (a script
  /// under `clients/macos/scripts/`, checked in output)". A checked-in
  /// generated file that no longer matches its source is the failure this
  /// catches.
  func testGeneratedFileMatchesTheCatalog() throws {
    let scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("vocabulary-\(UUID().uuidString).swift")
    defer { try? FileManager.default.removeItem(at: scratch) }

    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/bin/bash")
    process.arguments = [
      ChatFixture.repositoryRoot
        .appendingPathComponent("clients/macos/scripts/gen-vocabulary.sh").path,
      "--out", scratch.path,
    ]
    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    try process.run()
    let output = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    process.waitUntilExit()
    XCTAssertEqual(process.terminationStatus, 0, "the generator must succeed:\n\(output)")

    let regenerated = try String(contentsOf: scratch, encoding: .utf8)
    let checkedIn = try String(contentsOf: Self.generatedURL, encoding: .utf8)
    XCTAssertEqual(
      regenerated, checkedIn,
      "Vocabulary.swift is stale - run clients/macos/scripts/gen-vocabulary.sh and commit")
  }

  /// Spec 4: the web strings are the web's, verbatim.
  func testTheCatalogCarriesTheWebStringsVerbatim() throws {
    XCTAssertEqual(Vocabulary.railNewChat, "New chat")
    XCTAssertEqual(Vocabulary.railViewAllChats, "View all chats")
    XCTAssertEqual(Vocabulary.railNoConversations, "No conversations yet.")
    XCTAssertEqual(Vocabulary.railConversationsError, "Couldn't load your conversations")
    XCTAssertEqual(Vocabulary.railSearchPlaceholder, "Search data, knowledge, documents…")
    XCTAssertEqual(Vocabulary.libraryTitle, "Library")
    XCTAssertEqual(
      Vocabulary.libraryLede,
      "Everything here is what your agents can draw on. Your admin decides what data you can "
        + "reach; you choose what your agents can do with it.")
    XCTAssertEqual(Vocabulary.libraryAccessInStack, "Your agents use this")
    XCTAssertEqual(Vocabulary.libraryAccessAdd, "Add to my agents")
    XCTAssertEqual(Vocabulary.libraryEmpty, "Your library is empty")
    XCTAssertEqual(Vocabulary.libraryEmptyFiltered, "Nothing matches these filters")
    XCTAssertEqual(Vocabulary.agentsReadyLede, "Click one to open its builder — Chat starts a conversation.")
    XCTAssertEqual(Vocabulary.chatSuggestedForYou, "Suggested for you")
    XCTAssertEqual(Vocabulary.chatTrustLine, "Secure. Private. Always in sync.")
  }

  /// Spec 1/2: brand-templated strings interpolate the brand name.
  func testBrandAndCountInterpolation() {
    XCTAssertEqual(Vocabulary.chatAskAnything(brand: "Agnes"), "Ask Agnes anything")
    XCTAssertEqual(
      Vocabulary.libraryDefinitionsCounts(semanticModels: 3, metrics: 78, glossaryTerms: 18),
      "3 semantic models, 78 metrics, 18 glossary terms")
    XCTAssertEqual(
      Vocabulary.agentsCounts(knowledge: 3, tools: 7, surfaces: 2),
      "3 knowledge · 7 tools · 2 surfaces")
  }

  /// Spec 4: the exception registry is printed so a review sees every
  /// addition, and every initial entry the spec lists is present.
  func testDesktopOnlyRegistryIsPrintedAndComplete() {
    for exception in Vocabulary.exceptions {
      print("desktop_only: \(exception.key) = \"\(exception.text)\" - \(exception.rationale)")
      XCTAssertFalse(exception.rationale.isEmpty, "\(exception.key) needs a rationale")
    }
    let keys = Set(Vocabulary.exceptions.map(\.key))
    for required in [
      "desktop.settings", "desktop.developer", "desktop.developer.show_tools",
      "desktop.one_shot_run", "desktop.opens_in_your_browser", "desktop.manage_agent",
      "desktop.sign_out", "desktop.sign_out_confirmation", "desktop.sign_in",
      "desktop.update_cli", "desktop.copying", "desktop.suggestions_failed",
    ] {
      XCTAssertTrue(keys.contains(required), "the spec's initial registry entry \(required) is missing")
    }
  }

  /// Spec 4: "views use keys, never literals."
  func testNoUserFacingStringLiteralsInViews() throws {
    /// Files exempt from the literal scan, each with its reason.
    ///
    /// NOTE (Task 10, executed right after Task 1): the views below predate
    /// this vocabulary migration and belong to the pre-IA-parity MVP screens
    /// that later tasks in this plan replace or rewrite (spec section 6:
    /// `MarketplaceView`/`MarketplaceDetailView` -> `LibraryView`; `ChatView`,
    /// `ChatSidebarView`, `ChatComposerView`, `ChatTranscriptView`,
    /// `ChatInspectorView`, `ContentView`, `SettingsView` are reworked into
    /// the new IA). They are exempted here, not fixed in place, because
    /// rewriting them ahead of their own task would duplicate work the
    /// dedicated task already plans to do. Remove an entry as soon as its
    /// task migrates that view to `Vocabulary`.
    let exempt: [String: String] = [
      "ChatWorkspaceView.swift": "developer-only one-shot runner, retired from the primary IA",
      "InspectorComponents.swift": "developer-only protocol inspector",
      "AgentMarkdownView.swift": "renders agent content, holds no chrome strings",
      "ChatComposerView.swift": "pre-existing MVP view, migrated by a later IA-parity task",
      "ChatInspectorView.swift": "pre-existing MVP view, migrated by a later IA-parity task",
      "ChatSidebarView.swift": "pre-existing MVP view, migrated by a later IA-parity task",
      "ChatTranscriptView.swift": "pre-existing MVP view, migrated by a later IA-parity task",
      "ChatView.swift": "pre-existing MVP view, reworked by a later IA-parity task (spec 6)",
      "ContentView.swift": "pre-existing MVP view, migrated by a later IA-parity task",
      "MarketplaceDetailView.swift": "replaced by LibraryView in a later IA-parity task (spec 6)",
      "MarketplaceView.swift": "replaced by LibraryView in a later IA-parity task (spec 6)",
      "SettingsView.swift": "replaced by DesktopSettingsView in a later IA-parity task (spec 6)",
    ]
    /// SwiftUI initialisers whose first argument is user-facing text.
    let patterns = [
      "Text(\"", "Button(\"", "Label(\"", "Toggle(\"", "TextField(\"", "Menu(\"",
      ".help(\"", ".accessibilityLabel(\"", ".navigationTitle(\"", ".confirmationDialog(\"",
    ]
    let viewsDirectory = ChatFixture.repositoryRoot
      .appendingPathComponent("clients/macos/Sources/AgnesDesktop/Views")
    let files = try FileManager.default.contentsOfDirectory(
      at: viewsDirectory, includingPropertiesForKeys: nil
    ).filter { $0.pathExtension == "swift" }
    XCTAssertFalse(files.isEmpty, "the Views directory must not be empty")

    var offenders: [String] = []
    for file in files {
      let name = file.lastPathComponent
      if exempt[name] != nil { continue }
      let source = try String(contentsOf: file, encoding: .utf8)
      for (index, line) in source.split(separator: "\n", omittingEmptySubsequences: false)
        .enumerated()
      {
        let text = String(line)
        guard !text.trimmingCharacters(in: .whitespaces).hasPrefix("//") else { continue }
        guard patterns.contains(where: { text.contains($0) }) else { continue }
        offenders.append("\(name):\(index + 1): \(text.trimmingCharacters(in: .whitespaces))")
      }
    }

    XCTAssertTrue(
      offenders.isEmpty,
      "user-facing string literals must come from clients/shared/vocabulary.json through "
        + "Vocabulary (spec section 4); offenders:\n" + offenders.joined(separator: "\n"))
  }
}
