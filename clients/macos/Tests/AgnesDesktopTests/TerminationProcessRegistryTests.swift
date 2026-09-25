import Foundation
import XCTest

@testable import AgnesDesktop

/// External review C6: quitting must reach EVERY one-shot CLI child the app
/// spawned — the Library, Agents, Chats, dashboard and account models each
/// build their own `AgnesCLIClient`, which `TerminationCoordinator` used to
/// know nothing about — and must refuse new ones once it began.
@MainActor
final class TerminationProcessRegistryTests: XCTestCase {
  private var scratch: URL!

  override func setUp() async throws {
    scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-quit-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
  }

  override func tearDown() async throws {
    try? FileManager.default.removeItem(at: scratch)
  }

  /// A stand-in `agnes` that records its pid and then blocks, like a
  /// Library listing or `auth login` waiting on the network or a browser.
  private func blockingCLI() throws -> (URL, URL) {
    let pids = scratch.appendingPathComponent("pids")
    let script = scratch.appendingPathComponent("agnes")
    try """
      #!/bin/sh
      echo $$ >> '\(pids.path)'
      exec sleep 30
      """.write(to: script, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)
    return (script, pids)
  }

  private func recordedPIDs(_ file: URL) -> [pid_t] {
    let text = (try? String(contentsOf: file, encoding: .utf8)) ?? ""
    return text.split(separator: "\n").compactMap { pid_t($0) }
  }

  private func isAlive(_ pid: pid_t) -> Bool { kill(pid, 0) == 0 }

  func testQuitCancelsAndReapsBlockedLibraryUploadAndLoginChildren() async throws {
    let (agnes, pidFile) = try blockingCLI()
    let registry = CLIProcessRegistry()
    // Separate clients, as in the app: each model owns its own runner.
    let library = LibraryBrowseModel(
      cli: AgnesCLIClient(runner: SystemAgnesCLIProcessRunner(registry: registry)))
    let account = AccountModel(
      cli: AgnesCLIClient(runner: SystemAgnesCLIProcessRunner(registry: registry)))

    let listing = Task { await library.refresh(executable: agnes) }
    let upload = Task {
      await library.upload(file: URL(fileURLWithPath: "/tmp/notes.md"), executable: agnes)
    }
    let login = Task { await account.signIn(executable: agnes) }
    await waitUntil({ self.recordedPIDs(pidFile).count == 3 }, timeout: 10)
    let children = recordedPIDs(pidFile)
    XCTAssertEqual(children.count, 3)

    let chat = ChatModel(
      cli: ChatTestCLI(), executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    let coordinator = TerminationCoordinator(
      chat: chat, runs: AppModel(cli: ChatTestCLI(), defaults: InMemoryAppDefaults()),
      processes: registry, deadline: 20)
    var replies = 0
    coordinator.beginTermination { _ in replies += 1 }

    // New work is refused from the moment quitting began.
    await library.refresh(executable: agnes)
    XCTAssertEqual(recordedPIDs(pidFile).count, 3, "no CLI child may start once quitting began")

    await waitUntil({ replies == 1 }, timeout: 15)
    for pid in children {
      XCTAssertFalse(isAlive(pid), "child \(pid) must be cancelled and reaped before the reply")
    }
    _ = await (listing.value, upload.value, login.value)
  }

  func testQuitStopsTheRefreshTimerAndRefusesNewSweeps() async {
    let registry = CLIProcessRegistry()
    let cli = ChatTestCLI()
    let scheduler = TestRefreshScheduler()
    let chat = ChatModel(
      cli: cli, executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    let refresh = RefreshCoordinator(
      account: AccountModel(cli: cli), library: LibraryBrowseModel(cli: cli),
      agents: AgentsBrowseModel(cli: cli), chats: ChatsBrowseModel(cli: cli),
      dashboard: ChatDashboardModel(cli: cli), chat: chat, processes: registry,
      scheduler: scheduler)
    refresh.attach()
    var sweeps: [RefreshCoordinator.Reason] = []
    refresh.onSweepForTesting = { sweeps.append($0) }
    refresh.startTimer(executableProvider: { URL(fileURLWithPath: "/tmp/agnes") })
    await scheduler.waitUntilSleeping()

    let coordinator = TerminationCoordinator(
      chat: chat, runs: AppModel(cli: ChatTestCLI(), defaults: InMemoryAppDefaults()),
      processes: registry)
    coordinator.beginTermination { _ in }

    scheduler.tick()
    await refresh.refreshAll(reason: .foreground, executable: URL(fileURLWithPath: "/tmp/agnes"))
    refresh.startTimer(executableProvider: { URL(fileURLWithPath: "/tmp/agnes") })
    for _ in 0..<100 { await Task.yield() }
    XCTAssertEqual(sweeps, [], "no sweep may run once quitting began")
  }
}
