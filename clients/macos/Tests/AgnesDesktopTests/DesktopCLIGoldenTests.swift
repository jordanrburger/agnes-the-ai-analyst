import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

private let goldenUploadPath = "/tmp/pricing-notes.txt"
private let goldenAgent = "support-bot"

final class DesktopCLIGoldenTests: XCTestCase {
  private struct Entry: Decodable {
    let name: String
    let file: String
    let argv: [String]
    let call: String
    let parser: String
    let minItems: Int
  }

  private struct Manifest: Decodable {
    let entries: [Entry]
  }

  private typealias Call = @Sendable (AgnesCLIClient, URL) async throws -> Int

  private static let executable = URL(fileURLWithPath: "/tmp/agnes")

  private static let calls: [String: (parser: String, run: Call)] = [
    "whoami": ("parseWhoami", { c, e in _ = try await c.whoami(executable: e); return 1 }),
    "authStatus": ("parseAuthStatus", { c, e in _ = try await c.authStatus(executable: e); return 1 }),
    "authLogout": ("parseAuthLogout", { c, e in _ = try await c.authLogout(executable: e); return 1 }),
    "status": ("parseStatus", { c, e in _ = try await c.status(executable: e); return 1 }),
    "chatSuggestions": ("parseChatSuggestions", { c, e in try await c.chatSuggestions(executable: e).count }),
    "notificationCounts": (
      "NotificationCounts.decode", { c, e in try await c.notificationCounts(executable: e).count }
    ),
    "artifactDefaultWatchChannel": (
      "parseValue", { c, e in try await c.artifactDefaultWatchChannel(executable: e) == nil ? 0 : 1 }
    ),
    "listAgents": ("parseAgents", { c, e in try await c.listAgents(executable: e).count }),
    "agentCards": ("parseAgentCards", { c, e in try await c.agentCards(executable: e).count }),
    "agentUsage": (
      "parseAgentUsage", { c, e in _ = try await c.agentUsage(executable: e, agentSlug: goldenAgent); return 1 }
    ),
    "libraryUpload": (
      "parseLibraryRow",
      { c, e in
        _ = try await c.libraryUpload(executable: e, file: URL(fileURLWithPath: goldenUploadPath))
        return 1
      }
    ),
    "libraryList": (
      "parseLibraryList",
      { c, e in
        try await c.libraryList(executable: e, query: LibraryQuery()).tabs
          .flatMap(\.sections).flatMap(\.rows).count
      }
    ),
    "libraryShow": (
      "parseLibraryDetail",
      { c, e in _ = try await c.libraryShow(executable: e, kind: "files", id: "<file_id>"); return 1 }
    ),
    "search": (
      "parseSearch", { c, e in try await c.search(executable: e, term: "pricing", limit: 20).results.count }
    ),
    "listChatSessions": (
      "parseChatSessions",
      { c, e in try await c.listChatSessions(executable: e, scope: .active, limit: nil, cursor: nil).count }
    ),
    "listChatSessionsPage": (
      "parseChatSessionsPage",
      { c, e in
        try await c.listChatSessionsPage(executable: e, scope: .active, limit: nil, cursor: nil).rows.count
      }
    ),
    "chatTranscriptMessages": (
      "parseTranscriptMessages",
      { c, e in try await c.chatTranscriptMessages(executable: e, conversationID: "<session_id>").count }
    ),
    "agentConversations": (
      "parseAgentConversations", { c, e in try await c.agentConversations(executable: e).count }
    ),
    "createTopic": (
      "parseAgentThread",
      { c, e in
        _ = try await c.createTopic(executable: e, agentSlug: goldenAgent, title: "Pricing review")
        return 1
      }
    ),
    "agentThreads": (
      "parseAgentThreads",
      { c, e in
        try await c.agentThreads(executable: e, agentSlug: goldenAgent, closed: false, cursor: nil).rows.count
      }
    ),
    "notifications": (
      "parseNotifications",
      { c, e in
        try await c.notifications(executable: e, section: .updates, before: nil, limit: 50).items.count
      }
    ),
    "addStandingInstruction": (
      "parseInstructionChange",
      { c, e in
        _ = try await c.addStandingInstruction(
          executable: e, agentSlug: goldenAgent, text: "Answer in English.")
        return 1
      }
    ),
    "standingInstructions": (
      "StandingInstructionList.decode",
      { c, e in try await c.standingInstructions(executable: e, agentSlug: goldenAgent).items.count }
    ),
    "artifactList": (
      "ArtifactPage.decode", { c, e in try await c.artifactList(executable: e, query: ArtifactQuery()).rows.count }
    ),
    "artifactShow": (
      "ArtifactDetail.decode",
      { c, e in _ = try await c.artifactShow(executable: e, id: "<artifact_id>"); return 1 }
    ),
    "artifactVersions": (
      "ArtifactVersionRow.decodeList",
      { c, e in try await c.artifactVersions(executable: e, id: "<artifact_id>").count }
    ),
    "artifactComments": (
      "ArtifactComments.decode",
      { c, e in try await c.artifactComments(executable: e, id: "<artifact_id>").threads.count }
    ),
    "artifactText": (
      "ArtifactText.decode",
      { c, e in try await c.artifactText(executable: e, id: "<artifact_id>").content.isEmpty ? 0 : 1 }
    ),
    "artifactWatchIDs": (
      "parseValue", { c, e in try await c.artifactWatchIDs(executable: e, id: "<artifact_id>").count }
    ),
    "channelRail": ("ChannelRailRow.decodeRail", { c, e in try await c.channelRail(executable: e).count }),
    "channelShow": (
      "ChannelDetail.decode",
      { c, e in _ = try await c.channelShow(executable: e, channelID: "<channel_id>"); return 1 }
    ),
    "channelMembers": (
      "ChannelMember.decodeList",
      { c, e in try await c.channelMembers(executable: e, channelID: "<channel_id>").count }
    ),
    "createChannelThread": (
      "ChannelThread.decode",
      { c, e in
        _ = try await c.createChannelThread(executable: e, channelID: "<channel_id>", title: "Q4 numbers")
        return 1
      }
    ),
    "channelThreads": (
      "ChannelThread.decodeList",
      { c, e in
        try await c.channelThreads(executable: e, channelID: "<channel_id>", includeClosed: false).count
      }
    ),
    "postChannelMessage": (
      "ChannelPostResult.decode",
      { c, e in
        try await c.postChannelMessage(
          executable: e, threadID: "<thread_id>", text: "Hello team", ask: false, viaFile: false
        ).message == nil ? 0 : 1
      }
    ),
    "channelMessages": (
      "ChannelMessagePage.decode",
      { c, e in
        try await c.channelMessages(executable: e, threadID: "<thread_id>", afterSeq: 0, limit: 50)
          .messages.count
      }
    ),
    "markChannelThreadRead": (
      "ChannelReadResult.decode",
      { c, e in try await c.markChannelThreadRead(executable: e, threadID: "<thread_id>", seq: 1).readSeq }
    ),
  ]

  private static var directory: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("tests/fixtures/desktop_cli")
  }

  private static func manifest() throws -> [Entry] {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let data = try Data(contentsOf: directory.appendingPathComponent("manifest.json"))
    return try decoder.decode(Manifest.self, from: data).entries
  }

  private static func resolved(_ argv: [String]) -> [String] {
    argv.map { argument in
      guard argument.hasPrefix("{"), argument.hasSuffix("}") else { return argument }
      let name = String(argument.dropFirst().dropLast())
      return name == "upload_path" ? goldenUploadPath : "<\(name)>"
    }
  }

  func testEveryGoldenHasAProductionCallAndEveryCallHasAGolden() throws {
    let entries = try Self.manifest()
    XCTAssertEqual(
      Set(entries.map(\.call)), Set(Self.calls.keys),
      "tests/fixtures/desktop_cli/manifest.json and DesktopCLIGoldenTests.calls name different calls")
    for entry in entries {
      XCTAssertEqual(Self.calls[entry.call]?.parser, entry.parser, entry.name)
    }
  }

  func testEveryGoldenDecodesThroughTheProductionClientWithTheRecordedArguments() async throws {
    for entry in try Self.manifest() {
      let call = try XCTUnwrap(Self.calls[entry.call], "no call for \(entry.name)")
      let golden = try String(
        contentsOf: Self.directory.appendingPathComponent(entry.file), encoding: .utf8)
      let runner = GoldenRunner(standardOutput: golden)
      let items: Int
      do {
        items = try await call.run(AgnesCLIClient(runner: runner), Self.executable)
      } catch {
        XCTFail("\(entry.name): \(entry.parser) rejected \(entry.file): \(error)")
        continue
      }
      XCTAssertGreaterThanOrEqual(items, entry.minItems, "\(entry.name) decoded too few items")
      XCTAssertEqual(runner.arguments, [Self.resolved(entry.argv)], entry.name)
    }
  }
}

private final class GoldenRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  private let standardOutput: String
  private let lock = NSLock()
  private var recorded: [[String]] = []

  init(standardOutput: String) {
    self.standardOutput = standardOutput
  }

  var arguments: [[String]] {
    lock.withLock { recorded }
  }

  func run(
    requestID: UUID,
    executable: URL,
    arguments: [String],
    environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    lock.withLock { recorded.append(arguments) }
    return AgnesCLIProcessOutput(exitCode: 0, standardOutput: standardOutput, standardError: "")
  }

  func cancel(requestID: UUID) {}

  func cancelAll() {}
}
