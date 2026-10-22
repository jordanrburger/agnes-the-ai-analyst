import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

@MainActor
final class AgentsBrowseModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func cards() throws -> [AgentCard] {
    try AgnesCLIOutputParser.parseAgentCards(CLIFixture.text("handauthored_agent_list_cards"))
  }

  /// Spec 3.4: bands Ready and Drafts, in that order. The fixture's third
  /// card (`a_3`, shared, ready) exercises a shared card landing in Ready
  /// alongside the caller's own.
  func testSplitsIntoReadyAndDrafts() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards())
    let model = AgentsBrowseModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertEqual(model.ready.map(\.id), ["a_1", "a_3"])
    XCTAssertEqual(model.drafts.map(\.id), ["a_2"])
    XCTAssertFalse(model.isEmpty)
  }

  /// Spec 3.4: Chat "only when the agent has a usable slug".
  func testServerShapedCardsReadOwnershipAndCountsFromTheNestedCard() throws {
    let cards = try AgnesCLIOutputParser.parseAgentCards(
      CLIFixture.text("handauthored_agent_list_server_shape"))

    XCTAssertEqual(cards.map(\.ownership.kind), ["default", "mine"])
    XCTAssertEqual(cards[1].counts.knowledge, 2)
    XCTAssertEqual(cards[1].counts.tools, 3)
    XCTAssertEqual(cards.first { $0.ownership.kind == "default" }?.slug, "default")
  }

  func testChatIsOfferedOnlyWithASlug() throws {
    let all = try cards()
    XCTAssertTrue(all[0].canChat)
    XCTAssertFalse(all[1].canChat)
  }

  /// Spec 3.4 + 2.6: with a PAT the location is `browser`, so the card shows
  /// "Manage agent" and the desktop never mutates the agent itself.
  func testManagementRendersAsABrowserJump() throws {
    let card = try XCTUnwrap(cards().first)
    guard case .manageInBrowser(let path) = AgentsBrowseModel.trailingControl(for: card) else {
      return XCTFail("expected a browser jump, got \(AgentsBrowseModel.trailingControl(for: card))")
    }
    XCTAssertEqual(path, "/agents/a_1")
    XCTAssertEqual(AgentsBrowseModel.deleteControl(for: card), "/agents/a_1")
  }

  func testDefaultAndSharedOwnershipRenderTheirOwnControl() throws {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let defaultAgent = try decoder.decode(
      AgentCard.self,
      from: Data(
        #"{"id":"a_3","slug":"agnes","name":"Agnes","status":"ready","ownership":{"kind":"default"}}"#
          .utf8))
    guard case .defaultLock(let label) = AgentsBrowseModel.trailingControl(for: defaultAgent) else {
      return XCTFail("the default agent must render its lock")
    }
    XCTAssertEqual(label, Vocabulary.agentsDefault)
    XCTAssertNil(AgentsBrowseModel.deleteControl(for: defaultAgent), "the default agent has no delete")

    let shared = try decoder.decode(
      AgentCard.self,
      from: Data(
        #"{"id":"a_4","slug":"s","name":"S","status":"ready","ownership":{"kind":"shared","owner_name":"Monika"},"management":{"edit":{"available":false,"location":"browser","path":"/agents/a_4"},"delete":{"available":false}}}"#
          .utf8))
    guard case .sharedLabel(let owner) = AgentsBrowseModel.trailingControl(for: shared) else {
      return XCTFail("a shared agent must name its owner")
    }
    XCTAssertEqual(owner, Vocabulary.agentsOwnedBy(name: "Monika"))
    XCTAssertNil(AgentsBrowseModel.deleteControl(for: shared))
  }

  /// An ownership `kind` this build does not recognise must never be
  /// guessed as `mine` and given Manage/Delete.
  func testUnknownOwnershipKindRendersNoControl() throws {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let team = try decoder.decode(
      AgentCard.self,
      from: Data(
        #"{"id":"a_6","slug":"t","name":"T","status":"ready","ownership":{"kind":"team"},"management":{"edit":{"available":false,"location":"browser","path":"/agents/a_6"},"delete":{"available":false,"location":"browser","path":"/agents/a_6"}}}"#
          .utf8))
    XCTAssertEqual(AgentsBrowseModel.trailingControl(for: team), .none)
    XCTAssertNil(AgentsBrowseModel.deleteControl(for: team))
  }

  /// A card whose `ownership` object is missing entirely must decode to the
  /// same "unknown" sentinel as an unrecognised kind — never default to
  /// `mine` — so it, too, renders no control.
  func testMissingOwnershipRendersNoControl() throws {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let noOwnership = try decoder.decode(
      AgentCard.self,
      from: Data(
        #"{"id":"a_7","slug":"n","name":"N","status":"ready","management":{"edit":{"available":false,"location":"browser","path":"/agents/a_7"},"delete":{"available":false,"location":"browser","path":"/agents/a_7"}}}"#
          .utf8))
    XCTAssertNotEqual(noOwnership.ownership.kind, "mine")
    XCTAssertEqual(AgentsBrowseModel.trailingControl(for: noOwnership), .none)
    XCTAssertNil(AgentsBrowseModel.deleteControl(for: noOwnership))
  }

  /// A `mine` card whose edit action is not browser-located (or carries no
  /// path) still renders no control — `mine` alone is not enough.
  func testMineWithoutABrowserEditRendersNoControl() throws {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let noPath = try decoder.decode(
      AgentCard.self,
      from: Data(
        #"{"id":"a_8","slug":"m","name":"M","status":"ready","ownership":{"kind":"mine"},"management":{"edit":{"available":false,"location":"browser"},"delete":{"available":false}}}"#
          .utf8))
    XCTAssertEqual(AgentsBrowseModel.trailingControl(for: noPath), .none)
    XCTAssertNil(AgentsBrowseModel.deleteControl(for: noPath))
  }

  /// Model half: a refresh failure must never wipe an
  /// already-loaded list — the view's stale-data banner depends on
  /// `ready`/`drafts` surviving a subsequent failed `refresh`.
  func testFailedRefreshDoesNotWipeAnAlreadyLoadedList() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards())
    let model = AgentsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertFalse(model.isEmpty)

    cli.agentCardsResult = .failure(AgnesCLIError.invalidJSON("offline"))
    await model.refresh(executable: executable)

    XCTAssertFalse(model.isEmpty, "a failed refresh must not clear a loaded list")
    XCTAssertEqual(model.ready.map(\.id), ["a_1", "a_3"])
    XCTAssertNotNil(model.errorMessage)
  }

  /// `invalidate()` must fence an in-flight refresh from the OLD
  /// workspace, so its answer — arriving after the switch — cannot land
  /// under the new one (spec 3.9).
  func testInvalidateFencesAnInFlightRefresh() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards())
    let model = AgentsBrowseModel(cli: cli)
    cli.blockNextAgentCards()

    let inFlight = Task { await model.refresh(executable: executable) }
    await cli.waitUntilAgentCardsIsBlocked()

    model.invalidate()
    cli.resumeAgentCards()
    await inFlight.value

    XCTAssertTrue(model.isEmpty, "the superseded workspace's cards must not land after invalidate()")
    XCTAssertTrue(model.ready.isEmpty)
    XCTAssertTrue(model.drafts.isEmpty)
  }

  /// A status this build does not know (spec principle 6) lands in Drafts,
  /// rendered with its own label, never coerced into a known case.
  func testUnknownStatusLandsInDraftsWithItsLabel() async throws {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let paused = try decoder.decode(
      AgentCard.self,
      from: Data(
        #"{"id":"a_5","slug":"p","name":"P","status":"paused","ownership":{"kind":"mine"}}"#
          .utf8))
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success([paused])
    let model = AgentsBrowseModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertTrue(model.ready.isEmpty)
    XCTAssertEqual(model.drafts.map(\.id), ["a_5"])
    XCTAssertEqual(model.drafts.first?.statusLabel, "paused")
  }

  func testMissingCommandShowsTheUpdateState() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .failure(
      AgnesCLIError.typed(code: AgnesCLIError.commandUnavailableCode, message: "No such option"))
    let model = AgentsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertTrue(model.needsCLIUpdate)
    XCTAssertEqual(model.errorMessage, Vocabulary.desktopUpdateCLI)
  }

  /// A load failure that is not the missing-command state must read as an
  /// error, distinct from "no agents yet".
  func testOtherErrorsAreDistinctFromEmpty() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .failure(AgnesCLIError.invalidJSON("boom"))
    let model = AgentsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertFalse(model.needsCLIUpdate)
    XCTAssertNotNil(model.errorMessage)
    XCTAssertTrue(model.isEmpty)
  }

  /// An authentication failure is forwarded so `AccountModel` can move every
  /// screen to the signed-out state (spec 3.8).
  func testAuthenticationFailureIsForwarded() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "not signed in"))
    let model = AgentsBrowseModel(cli: cli)
    var forwarded: Error?
    model.onAuthenticationFailure = { error in forwarded = error }
    await model.refresh(executable: executable)
    XCTAssertNotNil(forwarded)
  }

  /// Review pattern (Library): the latest refresh always wins over a
  /// superseded, still-in-flight one.
  func testOverlappingRefreshesCoalesceOnTheLatest() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards())
    let model = AgentsBrowseModel(cli: cli)

    async let first = model.refresh(executable: executable)
    async let second = model.refresh(executable: executable)
    _ = await (first, second)

    XCTAssertEqual(model.ready.map(\.id), ["a_1", "a_3"])
    XCTAssertFalse(model.isLoading)
  }

  func testALoadCancelledWhileInFlightPublishesNothingWhenItLaterSucceeds() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards())
    let model = AgentsBrowseModel(cli: cli)
    cli.blockNextAgentCards()

    let inFlight = Task { await model.ensureLoaded(executable: executable) }
    await cli.waitUntilAgentCardsIsBlocked()
    model.cancelLoads()
    cli.resumeAgentCards()
    await inFlight.value

    XCTAssertTrue(model.isEmpty, "a cancelled load must not publish its late answer")
    XCTAssertNil(model.errorMessage)
    XCTAssertFalse(model.isLoading)
  }

  func testInvalidateClearsState() async throws {
    let cli = ChatTestCLI()
    cli.agentCardsResult = .success(try cards())
    let model = AgentsBrowseModel(cli: cli)
    await model.refresh(executable: executable)
    XCTAssertFalse(model.isEmpty)

    model.invalidate()

    XCTAssertTrue(model.ready.isEmpty)
    XCTAssertTrue(model.drafts.isEmpty)
    XCTAssertNil(model.errorMessage)
    XCTAssertFalse(model.needsCLIUpdate)
  }
}
