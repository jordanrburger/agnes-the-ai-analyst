import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

private let goldenUploadPath = "/tmp/pricing-notes.txt"
private let goldenAgent = "support-bot"

struct DesktopCLIWitness {
  let count: Int
  private let value: Any
  private let matches: (Any) -> Bool

  init<T: Equatable>(_ value: T, count: Int) {
    self.count = count
    self.value = value
    self.matches = { ($0 as? T) == value }
  }

  func same(as other: DesktopCLIWitness) -> Bool {
    matches(other.value)
  }
}

enum DesktopCLIContract {
  struct Field: Decodable {
    let path: String
    let type: String
    let required: Bool
  }

  struct Contract: Decodable {
    let parser: String
    let rows: String?
    let fields: [Field]
  }

  struct Entry: Decodable {
    let name: String
    let phase: String
    let file: String
    let argv: [String]
    let call: String
    let minItems: Int
  }

  struct Manifest: Decodable {
    let contracts: [String: Contract]
    let entries: [Entry]
  }

  typealias Call = @Sendable (AgnesCLIClient, URL) async throws -> DesktopCLIWitness

  static let executable = URL(fileURLWithPath: "/tmp/agnes")

  static let calls: [String: Call] = [
    "whoami": { c, e in DesktopCLIWitness(try await c.whoami(executable: e), count: 1) },
    "authStatus": { c, e in DesktopCLIWitness(try await c.authStatus(executable: e), count: 1) },
    "authLogout": { c, e in DesktopCLIWitness(try await c.authLogout(executable: e), count: 1) },
    "status": { c, e in DesktopCLIWitness(try await c.status(executable: e), count: 1) },
    "profileList": { c, e in
      let v = try await c.profileList(executable: e)
      return DesktopCLIWitness(v, count: v.profiles.count)
    },
    "chatSuggestions": { c, e in
      let v = try await c.chatSuggestions(executable: e)
      return DesktopCLIWitness(v, count: v.count)
    },
    "notificationCounts": { c, e in
      let v = try await c.notificationCounts(executable: e)
      return DesktopCLIWitness(v, count: v.count)
    },
    "artifactDefaultWatchChannel": { c, e in
      let v = try await c.artifactDefaultWatchChannel(executable: e)
      return DesktopCLIWitness(v, count: v == nil ? 0 : 1)
    },
    "listAgents": { c, e in
      let v = try await c.listAgents(executable: e)
      return DesktopCLIWitness(v, count: v.count)
    },
    "agentCards": { c, e in
      let v = try await c.agentCards(executable: e)
      return DesktopCLIWitness(v, count: v.count)
    },
    "agentUsage": { c, e in
      DesktopCLIWitness(try await c.agentUsage(executable: e, agentSlug: goldenAgent), count: 1)
    },
    "libraryUpload": { c, e in
      DesktopCLIWitness(
        try await c.libraryUpload(executable: e, file: URL(fileURLWithPath: goldenUploadPath)), count: 1)
    },
    "libraryList": { c, e in
      let v = try await c.libraryList(executable: e, query: LibraryQuery())
      return DesktopCLIWitness(v, count: v.tabs.flatMap(\.sections).flatMap(\.rows).count)
    },
    "libraryShow": { c, e in
      DesktopCLIWitness(try await c.libraryShow(executable: e, kind: "files", id: "<file_id>"), count: 1)
    },
    "search": { c, e in
      let v = try await c.search(executable: e, term: "pricing", limit: 20)
      return DesktopCLIWitness(v, count: v.results.count)
    },
    "listChatSessions": { c, e in
      let v = try await c.listChatSessions(executable: e, scope: .active, limit: nil, cursor: nil)
      return DesktopCLIWitness(v, count: v.count)
    },
    "listChatSessionsPage": { c, e in
      let v = try await c.listChatSessionsPage(executable: e, scope: .active, limit: nil, cursor: nil)
      return DesktopCLIWitness(v, count: v.rows.count)
    },
    "chatTranscriptMessages": { c, e in
      let v = try await c.chatTranscriptMessages(executable: e, conversationID: "<session_id>")
      return DesktopCLIWitness(v, count: v.count)
    },
    "agentConversations": { c, e in
      let v = try await c.agentConversations(executable: e)
      return DesktopCLIWitness(v, count: v.count)
    },
    "createTopic": { c, e in
      DesktopCLIWitness(
        try await c.createTopic(executable: e, agentSlug: goldenAgent, title: "Pricing review"), count: 1)
    },
    "agentThreads": { c, e in
      let v = try await c.agentThreads(executable: e, agentSlug: goldenAgent, closed: false, cursor: nil)
      return DesktopCLIWitness(v, count: v.rows.count)
    },
    "notifications": { c, e in
      let v = try await c.notifications(executable: e, section: .updates, before: nil, limit: 50)
      return DesktopCLIWitness(v, count: v.items.count)
    },
    "addStandingInstruction": { c, e in
      DesktopCLIWitness(
        try await c.addStandingInstruction(executable: e, agentSlug: goldenAgent, text: "Answer in English."),
        count: 1)
    },
    "standingInstructions": { c, e in
      let v = try await c.standingInstructions(executable: e, agentSlug: goldenAgent)
      return DesktopCLIWitness(v, count: v.items.count)
    },
    "artifactList": { c, e in
      let v = try await c.artifactList(executable: e, query: ArtifactQuery())
      return DesktopCLIWitness(v, count: v.rows.count)
    },
    "artifactShow": { c, e in
      DesktopCLIWitness(try await c.artifactShow(executable: e, id: "<artifact_id>"), count: 1)
    },
    "artifactVersions": { c, e in
      let v = try await c.artifactVersions(executable: e, id: "<artifact_id>")
      return DesktopCLIWitness(v, count: v.count)
    },
    "artifactComments": { c, e in
      let v = try await c.artifactComments(executable: e, id: "<artifact_id>")
      return DesktopCLIWitness(v, count: v.threads.count)
    },
    "artifactText": { c, e in
      let v = try await c.artifactText(executable: e, id: "<artifact_id>")
      return DesktopCLIWitness(v, count: v.content.isEmpty ? 0 : 1)
    },
    "artifactWatchIDs": { c, e in
      let v = try await c.artifactWatchIDs(executable: e, id: "<artifact_id>")
      return DesktopCLIWitness(v, count: v.count)
    },
    "channelRail": { c, e in
      let v = try await c.channelRail(executable: e)
      return DesktopCLIWitness(v, count: v.count)
    },
    "channelShow": { c, e in
      DesktopCLIWitness(try await c.channelShow(executable: e, channelID: "<channel_id>"), count: 1)
    },
    "channelMembers": { c, e in
      let v = try await c.channelMembers(executable: e, channelID: "<channel_id>")
      return DesktopCLIWitness(v, count: v.count)
    },
    "createChannelThread": { c, e in
      DesktopCLIWitness(
        try await c.createChannelThread(executable: e, channelID: "<channel_id>", title: "Q4 numbers"),
        count: 1)
    },
    "channelThreads": { c, e in
      let v = try await c.channelThreads(executable: e, channelID: "<channel_id>", includeClosed: false)
      return DesktopCLIWitness(v, count: v.count)
    },
    "postChannelMessage": { c, e in
      let v = try await c.postChannelMessage(
        executable: e, threadID: "<thread_id>", text: "Hello team", ask: false, viaFile: false)
      return DesktopCLIWitness(v, count: v.message == nil ? 0 : 1)
    },
    "channelMessages": { c, e in
      let v = try await c.channelMessages(executable: e, threadID: "<thread_id>", afterSeq: 0, limit: 50)
      return DesktopCLIWitness(v, count: v.messages.count)
    },
    "markChannelThreadRead": { c, e in
      let v = try await c.markChannelThreadRead(executable: e, threadID: "<thread_id>", seq: 1)
      return DesktopCLIWitness(v, count: v.readSeq)
    },
  ]

  static var directory: URL {
    ChatFixture.repositoryRoot.appendingPathComponent("tests/fixtures/desktop_cli")
  }

  static func manifest() throws -> Manifest {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let data = try Data(contentsOf: directory.appendingPathComponent("manifest.json"))
    return try decoder.decode(Manifest.self, from: data)
  }

  static func sample(_ entry: Entry) throws -> Any {
    let data = try Data(contentsOf: directory.appendingPathComponent(entry.file))
    return try JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed])
  }

  static func text(_ value: Any) throws -> String {
    let data = try JSONSerialization.data(withJSONObject: value, options: [.fragmentsAllowed, .sortedKeys])
    return String(decoding: data, as: UTF8.self)
  }

  static func steps(_ path: String) -> [String] {
    path.split(separator: ".").flatMap { segment -> [String] in
      segment.hasSuffix("[]")
        ? [String(segment.dropLast(2)), "[]"].filter { !$0.isEmpty } : [String(segment)]
    }
  }

  static func keeping(_ value: Any, _ paths: [[String]]) -> Any? {
    let here = paths.filter(\.isEmpty)
    let deeper = paths.filter { !$0.isEmpty }
    if !here.isEmpty, deeper.isEmpty { return value }
    if let array = value as? [Any] {
      let inner = deeper.filter { $0.first == "[]" }.map { Array($0.dropFirst()) }
      guard !inner.isEmpty else { return here.isEmpty ? nil : value }
      return array.map { keeping($0, inner) ?? [String: Any]() }
    }
    if let object = value as? [String: Any] {
      var kept: [String: Any] = [:]
      for (key, child) in object {
        let inner = deeper.filter { $0.first == key }.map { Array($0.dropFirst()) }
        guard !inner.isEmpty, let pruned = keeping(child, inner) else { continue }
        kept[key] = pruned
      }
      return kept.isEmpty && here.isEmpty ? nil : kept
    }
    return here.isEmpty ? nil : value
  }

  static func removing(_ value: Any, _ path: [String]) -> (Any, Bool) {
    guard let head = path.first else { return (value, false) }
    let rest = Array(path.dropFirst())
    if head == "[]", let array = value as? [Any] {
      var touched = false
      let mapped = array.map { element -> Any in
        let (next, hit) = removing(element, rest)
        touched = touched || hit
        return next
      }
      return (mapped, touched)
    }
    guard var object = value as? [String: Any], let child = object[head] else { return (value, false) }
    if rest.isEmpty {
      object.removeValue(forKey: head)
      return (object, true)
    }
    let (next, hit) = removing(child, rest)
    object[head] = next
    return (object, hit)
  }

  static func resolved(_ argv: [String]) -> [String] {
    argv.map { argument in
      guard argument.hasPrefix("{"), argument.hasSuffix("}") else { return argument }
      let name = String(argument.dropFirst().dropLast())
      return name == "upload_path" ? goldenUploadPath : "<\(name)>"
    }
  }

  static func decode(_ entry: Entry, text: String) async throws -> (DesktopCLIWitness, [[String]]) {
    let call = try XCTUnwrap(calls[entry.call], "no call for \(entry.name)")
    let runner = DesktopCLIGoldenRunner(standardOutput: text)
    let witness = try await call(AgnesCLIClient(runner: runner), executable)
    return (witness, runner.arguments)
  }
}

final class DesktopCLIGoldenTests: XCTestCase {
  typealias Contract = DesktopCLIContract

  func testEveryCallHasAContractAndEveryContractHasACall() throws {
    let manifest = try Contract.manifest()
    XCTAssertEqual(Set(manifest.contracts.keys), Set(Contract.calls.keys))
    XCTAssertEqual(Set(manifest.entries.map(\.call)), Set(Contract.calls.keys))
  }

  func testEverySampleDecodesThroughTheProductionClientWithTheRecordedArguments() async throws {
    for entry in try Contract.manifest().entries {
      let text = try Contract.text(try Contract.sample(entry))
      do {
        let (witness, arguments) = try await Contract.decode(entry, text: text)
        XCTAssertGreaterThanOrEqual(witness.count, entry.minItems, "\(entry.name) decoded too few items")
        XCTAssertEqual(arguments, [Contract.resolved(entry.argv)], entry.name)
      } catch {
        XCTFail("\(entry.name): the production parser rejected \(entry.file): \(error)")
      }
    }
  }

  func testASampleStrippedToTheContractDecodesToTheSameModel() async throws {
    let manifest = try Contract.manifest()
    for entry in manifest.entries {
      let contract = try XCTUnwrap(manifest.contracts[entry.call], entry.name)
      let sample = try Contract.sample(entry)
      let paths = contract.fields.map { Contract.steps($0.path) }
      let stripped = Contract.keeping(sample, paths) ?? [String: Any]()
      do {
        let (full, _) = try await Contract.decode(entry, text: try Contract.text(sample))
        let (lean, _) = try await Contract.decode(entry, text: try Contract.text(stripped))
        XCTAssertTrue(
          full.same(as: lean),
          "\(entry.name): the parser reads a field the contract for \(entry.call) does not list")
      } catch {
        XCTFail("\(entry.name): a sample stripped to the contract no longer decodes: \(error)")
      }
    }
  }

  func testEveryRequiredFieldIsOneTheParserDependsOn() async throws {
    let manifest = try Contract.manifest()
    var tried: Set<String> = []
    var mattered: Set<String> = []
    var callsWithRows: Set<String> = []
    for entry in manifest.entries {
      let contract = try XCTUnwrap(manifest.contracts[entry.call], entry.name)
      let paths = contract.fields.map { Contract.steps($0.path) }
      let stripped = Contract.keeping(try Contract.sample(entry), paths) ?? [String: Any]()
      let (baseline, _) = try await Contract.decode(entry, text: try Contract.text(stripped))
      if baseline.count > 0 { callsWithRows.insert(entry.call) }
      for field in contract.fields where field.required {
        let key = "\(entry.call) \(field.path)"
        let (without, removed) = Contract.removing(stripped, Contract.steps(field.path))
        guard removed else { continue }
        tried.insert(key)
        guard let decoded = try? await Contract.decode(entry, text: try Contract.text(without)),
          decoded.0.same(as: baseline)
        else {
          mattered.insert(key)
          continue
        }
      }
    }
    for (call, contract) in manifest.contracts {
      for field in contract.fields where field.required {
        let key = "\(call) \(field.path)"
        if tried.contains(key) {
          XCTAssertTrue(
            mattered.contains(key), "\(call): removing required \(field.path) changes nothing the parser returns")
        } else {
          XCTAssertTrue(
            field.path.contains("[]") && !callsWithRows.contains(call),
            "\(call): no sample carries required \(field.path), so its removal is never tried")
        }
      }
    }
  }
}

final class DesktopCLIGoldenRunner: AgnesCLIProcessRunning, @unchecked Sendable {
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
