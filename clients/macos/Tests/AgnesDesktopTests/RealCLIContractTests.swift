import XCTest

@testable import AgnesDesktop

/// The account and Library commands over the REAL `agnes` CLI of this
/// checkout, against `tests/chat_jsonl_fake_server.py`: real argv, real Typer
/// parsing, real HTTP, real JSON, decoded by the production parsers. The
/// one-shot tests in `ChatIntegrationTests` drive `ChatFakeChild`, which can
/// only echo what this package believes the CLI accepts — this suite is what
/// catches a desktop argv the real CLI rejects (it caught `agnes search
/// <term> --limit N --json` failing with "Missing argument 'QUERY'").
///
/// Env-gated like the `--jsonl` integration test: it needs the checkout's
/// `.venv`. `PYTHONPATH` points at this checkout, because the shared venv's
/// `agnes` may be an editable install of another worktree.
final class RealCLIContractTests: XCTestCase {
  private var server: Process?
  private var serverStdin: FileHandle?
  private var configDir: URL?

  override func tearDown() async throws {
    try? serverStdin?.close()
    if let server {
      let deadline = Date().addingTimeInterval(3)
      while server.isRunning && Date() < deadline {
        try? await Task.sleep(nanoseconds: 50_000_000)
      }
      if server.isRunning { server.terminate() }
    }
    server = nil
    serverStdin = nil
    if let configDir { try? FileManager.default.removeItem(at: configDir) }
    try await super.tearDown()
  }

  func testAccountAndLibraryCommandsAgainstTheRealCLI() async throws {
    try XCTSkipUnless(
      ProcessInfo.processInfo.environment["AGNES_DESKTOP_INTEGRATION"] == "1",
      "set AGNES_DESKTOP_INTEGRATION=1 to run the real-CLI contract test")
    let root = ChatFixture.repositoryRoot
    let python = root.appendingPathComponent(".venv/bin/python")
    let agnes = root.appendingPathComponent(".venv/bin/agnes")
    try XCTSkipUnless(
      FileManager.default.isExecutableFile(atPath: python.path)
        && FileManager.default.isExecutableFile(atPath: agnes.path),
      "the checkout has no .venv/bin/python + .venv/bin/agnes")

    let url = try startFakeServer(python: python, root: root)
    let config = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-desktop-contract-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: config, withIntermediateDirectories: true)
    configDir = config
    let client = AgnesCLIClient(
      runner: LayeredEnvironmentProcessRunner(environment: [
        "AGNES_SERVER": url,
        "AGNES_TOKEN": "test",
        "AGNES_CONFIG_DIR": config.path,
        "PYTHONPATH": root.path,
      ]))

    let identity = try await client.whoami(executable: agnes)
    XCTAssertEqual(identity.accountId, "u_1")
    XCTAssertEqual(identity.instance.webUrl, "https://example.com")

    let status = try await client.authStatus(executable: agnes)
    XCTAssertTrue(status.signedIn)
    XCTAssertEqual(status.accountId, "u_1")

    let library = try await client.libraryList(
      executable: agnes, query: LibraryQuery(filters: [.notAdded, .kind("data_package")]))
    XCTAssertEqual(library.tabs.first?.sections.first?.rows.first?.id, "dp_1")

    let detail = try await client.libraryShow(executable: agnes, kind: "data_package", id: "dp_1")
    XCTAssertEqual(detail.detailId, "dp_1")
    XCTAssertEqual(detail.tables, ["orders"])

    let added = try await client.libraryAdd(executable: agnes, kind: "data_package", id: "dp_1")
    XCTAssertTrue(added.access.member)
    let removed = try await client.libraryRemove(executable: agnes, kind: "data_package", id: "dp_1")
    XCTAssertFalse(removed.access.member)

    let file = config.appendingPathComponent("notes.md")
    try Data("hello".utf8).write(to: file)
    let uploaded = try await client.libraryUpload(executable: agnes, file: file)
    XCTAssertEqual(uploaded.id, "col_1")

    let results = try await client.search(executable: agnes, term: "crm", limit: 5)
    XCTAssertFalse(results.groups.isEmpty)

    let logout = try await client.authLogout(executable: agnes)
    XCTAssertFalse(logout.serverTokenRevoked, "the fake server has no token-revoke route")
  }

  private func startFakeServer(python: URL, root: URL) throws -> String {
    let process = Process()
    process.executableURL = python
    process.arguments = ["-m", "tests.chat_jsonl_fake_server"]
    process.currentDirectoryURL = root
    var environment = ProcessInfo.processInfo.environment
    environment["PYTHONUNBUFFERED"] = "1"
    process.environment = environment
    let output = Pipe()
    let input = Pipe()
    process.standardOutput = output
    process.standardInput = input
    process.standardError = FileHandle.nullDevice
    try process.run()
    server = process
    serverStdin = input.fileHandleForWriting
    // The server prints exactly one line, its base URL, then blocks on stdin.
    var line = Data()
    while true {
      let byte = output.fileHandleForReading.readData(ofLength: 1)
      if byte.isEmpty || byte == Data("\n".utf8) { break }
      line.append(byte)
    }
    let url = String(decoding: line, as: UTF8.self).trimmingCharacters(in: .whitespaces)
    guard url.hasPrefix("http") else {
      XCTFail("the fake server did not print its URL")
      throw CocoaError(.fileReadCorruptFile)
    }
    return url
  }
}

/// The production process runner with extra environment layered on top.
private struct LayeredEnvironmentProcessRunner: AgnesCLIProcessRunning {
  let environment: [String: String]
  private let base = SystemAgnesCLIProcessRunner()

  func run(
    requestID: UUID, executable: URL, arguments: [String], environment extra: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    try await base.run(
      requestID: requestID, executable: executable, arguments: arguments,
      environment: extra.merging(environment) { _, layered in layered })
  }

  func cancel(requestID: UUID) { base.cancel(requestID: requestID) }
  func cancelAll() { base.cancelAll() }
}
