import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class VocabularyTests: XCTestCase {
  private static var catalogURL: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("clients/shared/vocabulary.json")
  }

  private static var generatedURL: URL {
    ChatFixture.repositoryRoot
      .appendingPathComponent("clients/macos/Sources/AgnesCore/Generated/Vocabulary.swift")
  }

  private static var generatorURL: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("clients/macos/scripts/gen-vocabulary.sh")
  }

  private static var sourcesRoot: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("clients/macos/Sources/AgnesDesktop")
  }

  private static var coreSourcesRoot: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("clients/macos/Sources/AgnesCore")
  }

  /// Runs the generator against `catalog` (a fixture file written under
  /// `NSTemporaryDirectory()`) and returns (exit status, combined stdout+stderr).
  private func runGenerator(catalog: URL, out: URL) throws -> (Int32, String) {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/bin/bash")
    process.arguments = [
      Self.generatorURL.path,
      "--catalog", catalog.path,
      "--out", out.path,
    ]
    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    try process.run()
    let output = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    process.waitUntilExit()
    return (process.terminationStatus, output)
  }

  private func writeFixture(_ json: String) throws -> URL {
    let url = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("vocabulary-fixture-\(UUID().uuidString).json")
    try json.write(to: url, atomically: true, encoding: .utf8)
    return url
  }

  /// Spec 4: "`Vocabulary.swift` is generated from the catalog (a script
  /// under `clients/macos/scripts/`, checked in output)". A checked-in
  /// generated file that no longer matches its source is the failure this
  /// catches.
  func testGeneratedFileMatchesTheCatalog() throws {
    let scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("vocabulary-\(UUID().uuidString).swift")
    defer { try? FileManager.default.removeItem(at: scratch) }

    let (status, output) = try runGenerator(catalog: Self.catalogURL, out: scratch)
    XCTAssertEqual(status, 0, "the generator must succeed:\n\(output)")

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
    XCTAssertEqual(Vocabulary.libraryAccessInStack, "Agents can query this")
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
    // library.definitions_counts moved into desktop_only
    // (the web pluralizes each clause independently and omits the
    // semantic-model clause at zero, so this fixed template is not
    // claimed as the web's verbatim string) — the generated function name
    // and interpolation are unaffected by which catalog section owns it.
    XCTAssertEqual(
      Vocabulary.libraryDefinitionsCounts(semanticModels: 3, metrics: 78, glossaryTerms: 18),
      "3 semantic models, 78 metrics, 18 glossary terms")
    XCTAssertEqual(
      Vocabulary.agentsCounts(knowledge: 3, tools: 7, surfaces: 2),
      "3 knowledge · 7 tools · 2 surfaces")
  }

  /// A catalog-level sanity net independent of the rendered web check — no
  /// key text is empty, and no two DIFFERENT keys carry identical text by
  /// accident (a copy-paste mistake during a fix). A handful of texts are
  /// genuinely, verifiably shared between two web locations (the rail's
  /// "Library" nav label and the Library page's own `<h1>` render the same
  /// word; ditto "Agents"; "Delete" labels both the agent-card delete
  /// control and the chat-row delete action; "Upload a file" is the verified
  /// aria-label on both the chat composer's `+` button and the Library "+
  /// Add" menu's upload item) — those are allowlisted by key pair so a
  /// genuinely accidental duplicate still fails loudly.
  func testNoEmptyOrAccidentallyDuplicatedKeyText() throws {
    let data = try Data(contentsOf: Self.catalogURL)
    let json = try JSONSerialization.jsonObject(with: data) as? [String: Any]
    let keysSection = json?["keys"] as? [String: [String: Any]] ?? [:]
    let desktopOnlySection = json?["desktop_only"] as? [String: [String: Any]] ?? [:]

    var textToKeys: [String: [String]] = [:]
    for (key, entry) in keysSection {
      let text = entry["text"] as? String ?? ""
      XCTAssertFalse(text.isEmpty, "keys.\(key) has empty text")
      textToKeys[text, default: []].append(key)
    }
    for (key, entry) in desktopOnlySection {
      let text = entry["text"] as? String ?? ""
      XCTAssertFalse(text.isEmpty, "desktop_only.\(key) has empty text")
      textToKeys[text, default: []].append("desktop_only:" + key)
    }

    /// Known-intentional shared strings, as a sorted pair of the two keys
    /// that legitimately carry the same text (verified against the web:
    /// each pair really does render the identical word or aria-label in
    /// two different chrome positions).
    let allowedDuplicatePairs: Set<[String]> = [
      ["desktop_only:library.title", "rail.library", "search.group_library"],
      ["rail.chats", "rail.chats_heading", "search.group_chats"],
      ["agents.title", "rail.agents"],
      ["agents.delete", "chats.delete"],
      ["chat.attach_file", "desktop_only:library.upload_file"],
      // The Library detail sheet's "Agents" field label (the agents bundled
      // inside a plugin, verbatim from marketplace_plugin_detail.html's
      // `buildCardSection('Agents', …)`) is the same plain word as the
      // Agents screen title and the rail's Agents entry — three different
      // referents, one correct English word for each.
      ["agents.title", "library.detail_agents", "rail.agents", "search.group_agents"],
      // The search popover's "Knowledge" group heading
      // (`global_search.js`'s `GROUPS` — the corporate-memory result
      // bucket) is the same plain English word as the Library tab named
      // "Knowledge" — two different screens, one correct word each.
      ["desktop_only:library.tab_knowledge", "desktop_only:search.group_knowledge"],
      // Library and Chats each get their own paging "Load more" row —
      // two independent lists, one word. Both are desktop_only since
      // the main merge (the web pages page by cursor without a "Load
      // more" control of their own).
      [
        "desktop_only:artifacts.load_more", "desktop_only:chats.load_more",
        "desktop_only:library.load_more",
      ],
      ["desktop_only:artifacts.sort_title", "desktop_only:chats.column_title"],
      ["channels.kind_agent", "desktop_only:chats.column_agent", "desktop_only:desktop.inspector_agent"],
      ["desktop_only:artifacts.comment_dismissed", "desktop_only:chat.question_dismissed"],
      ["desktop_only:artifacts.watch", "desktop_only:inbox.kind_watch"],
      // The Agents card's "Shared with you" lock badge and the Library
      // ownership filter's "Shared with you" chip (the web's own
      // `_OWNERSHIP_LABELS['shared_with_me']`) are the same relationship
      // described on two screens.
      ["agents.shared_with_you", "desktop_only:library.filter_shared"],
      // The developer-only protocol inspector's field labels are the
      // plain English words for what they show, coinciding with an
      // existing chrome string by accident of vocabulary, not by any
      // relationship between the two surfaces.
      ["desktop_only:chats.column_agent", "desktop_only:desktop.inspector_agent"],
      ["desktop_only:desktop.inspector_state", "desktop_only:desktop.library_detail_state"],
      // The Library ownership facet's "Shared with you" option
      // (`library.html`'s `[data-cat="ownership"]` checkbox for
      // `shared_with_me`) is the same plain English phrase the Agents
      // screen already uses for its own sharing state — two different
      // surfaces, one correct phrase each.
      ["agents.shared_with_you", "desktop_only:library.filter_shared"],
      ["rail.artifacts", "search.group_artifacts"],
      ["desktop_only:desktop.menu_settings", "menu.profile"],
      ["agents.ready", "agents.status_ready"],
      ["agents.status_draft", "desktop_only:artifacts.status_draft"],
      // The native artifact reader and its comments inspector reuse plain
      // words other surfaces already carry: an untitled artifact and an
      // untitled agent, the reader's Pages menu and the search group of
      // Pages, the Owner filter and the Library's Owner column, an
      // artifact's Details and an agent's Details, dismissing a comment and
      // a question, the Open comment status and the Open action, reopening
      // a comment and a topic. Same word, different referents.
      ["agents.untitled", "desktop_only:artifacts.untitled"],
      ["desktop_only:reader.pages", "search.group_pages"],
      ["desktop_only:artifacts.filter_owner", "desktop_only:library.column_owner"],
      ["desktop_only:agents.details", "desktop_only:reader.details"],
      ["desktop_only:chat.question_dismiss", "desktop_only:comments.dismiss"],
      ["desktop_only:comments.status_open", "desktop_only:inbox.open"],
      ["desktop_only:comments.reopen", "desktop_only:rail.reopen_topic"],
    ]

    for (text, keys) in textToKeys where keys.count > 1 {
      let sortedKeys = keys.sorted()
      XCTAssertTrue(
        allowedDuplicatePairs.contains(sortedKeys),
        "keys \(sortedKeys) unexpectedly share identical text \(text.debugDescription); "
          + "if this is intentional, add \(sortedKeys) to allowedDuplicatePairs with a reason")
    }
  }

  /// Spec 4: the exception registry is printed so a reviewer sees every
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
      // The spec's "reconnect and uncertainty copy from #2488" — the
      // failed-refresh notice, the server's 409 wording, and the non-409
      // send rejection.
      "desktop.offline_notice", "desktop.answering_elsewhere", "desktop.send_rejected",
    ] {
      XCTAssertTrue(keys.contains(required), "the spec's initial registry entry \(required) is missing")
    }
  }

  /// The literal-scan exempt list, keyed by path RELATIVE TO
  /// `Sources/AgnesDesktop` (not basename) so a moved file loses its
  /// exemption rather than silently keeping it. Two kinds of entry:
  ///
  /// - "permanent" entries: developer-only surfaces the spec deliberately
  ///   keeps outside the vocabulary migration forever (no task retires
  ///   these — say so explicitly rather than implying one will).
  /// - "remove when Task N ..." entries: pre-existing MVP screens this task
  ///   (Task 10, run second per the plan's Task Order) declines to rewrite
  ///   because the dedicated task already plans to. Each names the task
  ///   from `docs/superpowers/plans/2026-09-15-desktop-web-ia-parity-desktop.md`
  ///   that owns migrating or deleting that file, per its own Files list.
  ///
  /// `exemptCount` is pinned below: shrinking this map (a task actually
  /// migrating one of its files) requires touching the constant too, so the
  /// guard cannot quietly stay vacuous forever.
  private static let exempt: [String: String] = [
    "Views/ChatWorkspaceView.swift":
      "permanent — developer-only one-shot runner, retired from the primary IA",
    "Views/InspectorComponents.swift":
      "permanent — developer-only protocol inspector",
    "Views/AgentMarkdownView.swift":
      "permanent — renders agent content, holds no chrome strings",
  ]

  /// Only decreases. A task migrating one of the entries above to
  /// `Vocabulary` must delete its `exempt` row AND lower this number in the
  /// same diff — the guard cannot go quietly vacuous again.
  ///
  /// `Views/ChatInspectorView.swift`'s ~15 field labels are now
  /// `desktop_only` catalog entries — its exempt row is gone and this
  /// count drops from 4 to 3.
  private static let exemptCount = 3

  /// Spec 4: "views use keys, never literals." Recursively walks the whole
  /// `Sources/AgnesDesktop` tree (not just `Views/`, and not just its top
  /// level) — a view in a subdirectory, or a literal in
  /// `AgnesDesktopApp.swift` / `ViewModels/`, must not be able to hide from
  /// this guard the way `FileManager.contentsOfDirectory` let it.
  func testNoUserFacingStringLiteralsInSources() throws {
    XCTAssertEqual(
      Self.exempt.count, Self.exemptCount,
      "the exempt map and exemptCount drifted — update both together")

    /// SwiftUI initialisers whose first argument is user-facing text.
    /// Extended past the original SwiftUI-basics list with the controls
    /// later tasks are expected to use: navigation, pickers, alerts,
    /// search, and explicit verbatim text.
    let patterns = [
      "Text(\"", "Text(verbatim: \"", "Button(\"", "Label(\"", "Toggle(\"", "TextField(\"",
      "SecureField(\"", "Menu(\"", "Link(\"", "Picker(\"", "Section(\"", "NavigationLink(\"",
      ".help(\"", ".accessibilityLabel(\"", ".navigationTitle(\"", ".confirmationDialog(\"",
      ".alert(\"", ".searchable(",
    ]

    var swiftFiles: [(relativePath: String, url: URL)] = []
    for root in [Self.sourcesRoot, Self.coreSourcesRoot] {
      guard
        let enumerator = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)
      else {
        XCTFail("could not enumerate \(root.path)")
        return
      }
      for case let url as URL in enumerator where url.pathExtension == "swift" {
        let relativePath = url.path.replacingOccurrences(of: root.path + "/", with: "")
        swiftFiles.append((relativePath, url))
      }
    }
    XCTAssertFalse(swiftFiles.isEmpty, "Sources/AgnesDesktop must not be empty")

    var offenders: [String] = []
    var exemptedFilesSeen: Set<String> = []
    for (relativePath, url) in swiftFiles {
      if let reason = Self.exempt[relativePath] {
        exemptedFilesSeen.insert(relativePath)
        print("vocabulary literal-scan: skipping \(relativePath) — \(reason)")
        continue
      }
      let source = try String(contentsOf: url, encoding: .utf8)
      for (index, line) in source.split(separator: "\n", omittingEmptySubsequences: false)
        .enumerated()
      {
        let text = String(line)
        guard !text.trimmingCharacters(in: .whitespaces).hasPrefix("//") else { continue }
        guard patterns.contains(where: { text.contains($0) }) else { continue }
        offenders.append("\(relativePath):\(index + 1): \(text.trimmingCharacters(in: .whitespaces))")
      }
    }

    // Every exempt entry must actually name a file that still exists — a
    // stale row (its file already deleted by the task that owns it) should
    // have been removed along with the deletion, not left as dead exemption.
    for key in Self.exempt.keys where !exemptedFilesSeen.contains(key) {
      XCTFail("exempt entry \(key) does not match any file under Sources/AgnesDesktop — remove it")
    }

    XCTAssertTrue(
      offenders.isEmpty,
      "user-facing string literals must come from clients/shared/vocabulary.json through "
        + "Vocabulary (spec section 4); offenders:\n" + offenders.joined(separator: "\n"))
  }

  /// The line-pattern scan above only catches a literal passed straight to a
  /// SwiftUI initializer — it never saw `ChatGateReason`
  /// (`Models/ChatRendering.swift`), a "shown under a disabled control"
  /// reason enum whose two `static let`s were plain string literals with no
  /// SwiftUI call in sight. Named "reason" enums documented as user-facing
  /// (`ChatGateReason`, `SendBlockedReason` — both say so in their own doc
  /// comments) must build every member from `Vocabulary.*`, never a raw `"…"`
  /// literal.
  func testGateReasonEnumsBuildEveryMemberFromTheCatalog() throws {
    let url = Self.sourcesRoot.appendingPathComponent("Models/ChatRendering.swift")
    let source = try String(contentsOf: url, encoding: .utf8)
    for enumName in ["ChatGateReason", "SendBlockedReason"] {
      guard let range = source.range(of: "enum \(enumName) {"),
        let closeRange = source.range(of: "\n}", range: range.upperBound..<source.endIndex)
      else {
        XCTFail("could not find `enum \(enumName)` in ChatRendering.swift")
        continue
      }
      let body = source[range.upperBound..<closeRange.lowerBound]
      for line in body.split(separator: "\n") {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("static let") else { continue }
        XCTAssertTrue(
          trimmed.contains("Vocabulary."),
          "\(enumName) has a raw string literal, not a Vocabulary reference: \(trimmed)")
      }
    }
  }

  // MARK: - Generator validation

  func testGeneratorRejectsAMissingKey() throws {
    let out = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("vocab-missing-\(UUID().uuidString).swift")
    defer { try? FileManager.default.removeItem(at: out) }
    let catalog = try writeFixture(
      """
      {"version": 1, "keys": {"broken.key": {"vars": []}}, "desktop_only": {}}
      """)
    defer { try? FileManager.default.removeItem(at: catalog) }

    let (status, output) = try runGenerator(catalog: catalog, out: out)
    XCTAssertNotEqual(status, 0, "a key with no text must fail the generator")
    XCTAssertTrue(
      output.contains("broken.key"), "the failure must name the offending key:\n\(output)")
  }

  func testGeneratorRejectsADuplicateKey() throws {
    let out = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("vocab-dupe-\(UUID().uuidString).swift")
    defer { try? FileManager.default.removeItem(at: out) }
    // A literal repeated JSON key: object_pairs_hook sees both occurrences.
    let catalog = try writeFixture(
      """
      {"version": 1, "keys": {
        "dup.key": {"text": "First", "vars": []},
        "dup.key": {"text": "Second", "vars": []}
      }, "desktop_only": {}}
      """)
    defer { try? FileManager.default.removeItem(at: catalog) }

    let (status, output) = try runGenerator(catalog: catalog, out: out)
    XCTAssertNotEqual(status, 0, "a duplicate key must fail the generator")
    XCTAssertTrue(
      output.contains("dup.key"), "the failure must name the offending key:\n\(output)")
  }

  func testGeneratorRejectsAnUnknownVariable() throws {
    let out = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("vocab-unknownvar-\(UUID().uuidString).swift")
    defer { try? FileManager.default.removeItem(at: out) }
    let catalog = try writeFixture(
      """
      {"version": 1, "keys": {
        "bad.interp": {"text": "Hello {brand}", "vars": []}
      }, "desktop_only": {}}
      """)
    defer { try? FileManager.default.removeItem(at: catalog) }

    let (status, output) = try runGenerator(catalog: catalog, out: out)
    XCTAssertNotEqual(
      status, 0, "an undeclared {placeholder} not listed in 'vars' must fail the generator")
    XCTAssertTrue(
      output.contains("bad.interp"), "the failure must name the offending key:\n\(output)")
  }
}
