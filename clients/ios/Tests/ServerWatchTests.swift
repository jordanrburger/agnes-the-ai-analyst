import XCTest

@testable import AgnesPhone

@MainActor
final class ServerWatchTests: XCTestCase {
  private let a = "https://a.example.com"
  private let b = "https://b.example.com"

  private func eventually(_ condition: () async -> Bool) async -> Bool {
    for _ in 0..<2_000 {
      if await condition() { return true }
      try? await Task.sleep(for: .milliseconds(1))
    }
    return await condition()
  }

  func testOnlyTheGatewaysAnswersMeanTheServerIsAway() {
    let gateway = Data(#"{"error":"server_upgrading","detail":"Agnes is upgrading.","retry_after":15}"#.utf8)
    func of(_ status: Int, _ body: String, maintenance: String? = nil, retryAfter: String? = nil) -> ServerSignal {
      ServerSignal.of(status: status, body: Data(body.utf8), maintenance: maintenance, retryAfter: retryAfter)
    }
    XCTAssertEqual(
      ServerSignal.of(status: 503, body: gateway, maintenance: nil, retryAfter: nil), .updating(retryAfter: 15))
    XCTAssertEqual(of(503, "", maintenance: "upgrading", retryAfter: "20"), .updating(retryAfter: 20))
    XCTAssertEqual(of(502, "<html>Bad gateway</html>"), .maybe(retryAfter: nil))
    XCTAssertEqual(of(504, "", retryAfter: "7"), .maybe(retryAfter: 7))
    XCTAssertEqual(of(503, #"{"detail":{"code":"chat_disabled"}}"#), .answered)
    XCTAssertEqual(of(503, #"{"error":"push_not_enabled"}"#), .answered)
    XCTAssertEqual(of(500, ""), .answered)
    XCTAssertEqual(of(401, #"{"error":"server_upgrading"}"#), .answered)

    let away = APIError.normalize(status: 503, body: gateway, retryAfter: nil)
    XCTAssertTrue(away.isServerAway)
    XCTAssertTrue(away.isServerUpdating)
    XCTAssertFalse(away.isFeatureOff)
    XCTAssertEqual(OfflineFailure.of(away), .unavailable)
    XCTAssertEqual(CommentOutcome.of(away), .unknown)
    let maybe = APIError.normalize(status: 502, body: Data("<html>".utf8), retryAfter: nil)
    XCTAssertTrue(maybe.isServerAway)
    XCTAssertFalse(maybe.isServerUpdating)
    XCTAssertEqual(
      APIError.normalize(status: 503, body: Data(#"{"detail":{"code":"chat_disabled"}}"#.utf8), retryAfter: nil),
      .chatDisabled)
  }

  func testTheWaitStartsWithTheServersOwnAndGrowsToHalfAMinute() {
    var backoff = ServerBackoff()
    XCTAssertEqual(backoff.next(retryAfter: 15, jitter: 0), 15)
    XCTAssertEqual(backoff.next(retryAfter: 15, jitter: 0), 22.5)
    XCTAssertEqual(backoff.next(retryAfter: nil, jitter: 0), 30)
    XCTAssertEqual(backoff.next(retryAfter: 600, jitter: 0), 30)
    var eager = ServerBackoff()
    XCTAssertEqual(eager.next(retryAfter: 0, jitter: 0), 5)
    var spread = ServerBackoff()
    XCTAssertEqual(spread.next(retryAfter: 10, jitter: 1), 12)
  }

  func testEveryScreenSharesOneProbeAndTheReturnIsToldOnce() async {
    let server = FakeGateway()
    let watch = ServerWatch(probe: server.probe, sleep: server.sleep, jitter: { 0 }, clock: server.clock)
    watch.active = true
    let origin = a
    for _ in 0..<5 { watch.heard(.updating(retryAfter: 15), origin: origin, started: server.clock()) }
    let slept = await eventually { await server.sleeping == 1 }
    XCTAssertTrue(slept)
    await server.answer(.updating(retryAfter: 15))
    await server.wake()
    let again = await eventually { await server.delays.count == 2 }
    XCTAssertTrue(again)
    let delays = await server.delays
    XCTAssertEqual(delays, [15, 22.5])
    let asked = await server.asked
    XCTAssertEqual(asked, [origin])
    XCTAssertEqual(watch.outage(origin)?.waited, 15)
    await server.answer(.answered)
    await server.wake()
    let back = await eventually { !watch.isAway(origin) }
    XCTAssertTrue(back)
    XCTAssertEqual(watch.returns(origin), 1)
    watch.heard(.updating(retryAfter: 15), origin: origin, started: server.clock() - .seconds(60))
    XCTAssertFalse(watch.isAway(origin))
  }

  func testAnAnswerAskedForBeforeTheOutageDoesNotEndItAndALaterOneDoes() {
    let watch = ServerWatch(probe: { _ in nil }, sleep: { _ in throw CancellationError() })
    let before = ContinuousClock.now
    watch.heard(.maybe(retryAfter: nil), origin: a, started: before, now: before + .seconds(1))
    XCTAssertEqual(watch.outage(a)?.kind, .maybe)
    watch.heard(.updating(retryAfter: nil), origin: a, started: before, now: before + .seconds(2))
    watch.heard(.maybe(retryAfter: nil), origin: a, started: before, now: before + .seconds(3))
    XCTAssertEqual(watch.outage(a)?.kind, .updating)
    watch.heard(.answered, origin: a, started: before + .seconds(2))
    XCTAssertTrue(watch.isAway(a))
    watch.heard(.answered, origin: a, started: before + .seconds(4))
    XCTAssertFalse(watch.isAway(a))
    XCTAssertEqual(watch.returns(a), 1)
  }

  func testItProbesOnlyInTheForegroundStopsOnSignOutAndKeepsServersApart() async {
    let server = FakeGateway()
    let watch = ServerWatch(probe: server.probe, sleep: server.sleep, jitter: { 0 })
    let (a, b) = (a, b)
    watch.heard(.updating(retryAfter: 15), origin: a, started: .now)
    try? await Task.sleep(for: .milliseconds(20))
    var asked = await server.asked
    XCTAssertEqual(asked, [])
    XCTAssertTrue(watch.isAway(a))
    XCTAssertFalse(watch.isAway(b))
    await server.answer(.updating(retryAfter: 15))
    watch.active = true
    let probed = await eventually { await server.asked == [a] }
    XCTAssertTrue(probed)
    let waits = await eventually { await server.sleeping == 1 }
    XCTAssertTrue(waits)
    watch.end(a)
    XCTAssertFalse(watch.isAway(a))
    XCTAssertEqual(watch.returns(a), 0)
    await server.wake()
    try? await Task.sleep(for: .milliseconds(20))
    asked = await server.asked
    XCTAssertEqual(asked, [a])
  }

  func testAfterFiveMinutesItSaysSoAndAsksForATryThatChecksAtOnce() async {
    let server = FakeGateway()
    await server.answer(.updating(retryAfter: 30))
    let watch = ServerWatch(probe: server.probe, sleep: server.sleep, jitter: { 0 }, clock: server.clock)
    watch.active = true
    let origin = a
    watch.heard(.updating(retryAfter: 30), origin: origin, started: server.clock())
    for round in 1...10 {
      if round == 4 { await server.answer(nil) }
      let sleeping = await eventually { await server.delays.count == round }
      XCTAssertTrue(sleeping)
      XCTAssertEqual(watch.outage(origin)?.slow, false)
      await server.wake()
    }
    let slow = await eventually { watch.outage(origin)?.slow == true }
    XCTAssertTrue(slow)
    XCTAssertEqual(watch.outage(origin)?.kind, .slow)
    _ = await eventually { await server.sleeping == 1 }
    await server.answer(.answered)
    watch.tryAgain(origin)
    let back = await eventually { !watch.isAway(origin) }
    XCTAssertTrue(back)
    await server.wake()
  }

  func testAProbeAskedBeforeANewerRefusalDoesNotEndTheOutage() async {
    let server = FakeGateway()
    await server.holdProbes()
    await server.answer(.answered)
    let watch = ServerWatch(probe: server.probe, sleep: server.sleep, jitter: { 0 }, clock: server.clock)
    watch.active = true
    let origin = a
    watch.heard(.updating(retryAfter: 15), origin: origin, started: server.clock())
    _ = await eventually { await server.sleeping == 1 }
    await server.wake()
    let asking = await eventually { await server.probing == 1 }
    XCTAssertTrue(asking)
    server.advance(1)
    watch.heard(.updating(retryAfter: 15), origin: origin, started: server.clock())
    await server.releaseProbes()
    let waitsAgain = await eventually { await server.sleeping == 1 }
    XCTAssertTrue(waitsAgain)
    XCTAssertTrue(watch.isAway(origin))
    XCTAssertEqual(watch.returns(origin), 0)
    await server.wake()
    _ = await eventually { await server.probing == 1 }
    await server.releaseProbes()
    let back = await eventually { watch.returns(origin) == 1 }
    XCTAssertTrue(back)
  }

  func testALateFailureIsTriedOnceMoreAndOnlyMaintenanceLooksCalm() {
    let outage = ServerOutage(certain: true)
    XCTAssertTrue(ServerText.triesByItself(ServerText.updating, outage: nil))
    XCTAssertTrue(ServerText.triesByItself(ServerText.maybe, outage: nil))
    XCTAssertFalse(ServerText.triesByItself(ServerText.updating, outage: outage))
    XCTAssertFalse(ServerText.triesByItself(ServerText.readerAway, outage: nil))
    XCTAssertTrue(ServerText.showsCalm(ServerText.readerAway, outage: nil))
    let denied = APIError.server(status: 403, code: "insufficient_level", message: "You cannot open this.").userMessage
    XCTAssertFalse(ServerText.showsCalm(denied, outage: outage))
    let noConnection = APIError.transport("").userMessage
    XCTAssertTrue(ServerText.showsCalm(noConnection, outage: outage))
    XCTAssertFalse(ServerText.showsCalm(noConnection, outage: nil))
  }

  func testOnlyTheRoutesOfTheChatProcessAreKeptApart() {
    for path in ["/api/chat/sessions/s1/messages", "/api/chat/sessions/s1/ticket", "/api/v1/agents/analyst/conversation"] {
      XCTAssertTrue(AgnesAPI.isGateway(path), path)
    }
    for path in [
      "/api/health", "/api/artifacts", "/api/v1/agents", "/api/v1/agents/analyst/topics",
      "/api/v1/agents/analyst/conversation/read", "/api/v1/agent-conversations",
    ] {
      XCTAssertFalse(AgnesAPI.isGateway(path), path)
    }
  }

  func testTheChatsOwnWaitGrowsCountsOnAndEndsOnlyWithAnAnswer() {
    var patience = ServerPatience()
    let away = APIError.server(status: 503, code: ServerSignal.code, message: nil)
    XCTAssertNil(patience.refused(.transport("gone"), jitter: 0))
    XCTAssertNil(patience.outage)
    XCTAssertEqual(patience.refused(away, jitter: 0), 15)
    patience.waited(15)
    XCTAssertEqual(patience.refused(.transport("gone"), jitter: 0), 22.5)
    patience.waited(290)
    XCTAssertEqual(patience.refused(away, jitter: 0), 30)
    XCTAssertEqual(patience.outage?.kind, .slow)
    XCTAssertNil(patience.refused(.server(status: 404, code: "not_found", message: nil), jitter: 0))
    patience.answered()
    XCTAssertNil(patience.outage)
    XCTAssertEqual(patience.refused(away, jitter: 0), 15)
  }

  func testACoverThatFailedIsLoadedAgainAfterTheReturnAlsoWhenItFailedLate() async {
    let api = AgnesAPI(origin: URL(string: a)!, token: nil)
    let gate = CoverGate()
    let loader = CoverLoader(api: api, fetch: gate.fetch)
    let cover = a + "/cover.png"
    _ = await loader.load(cover)
    _ = await loader.load(cover)
    XCTAssertEqual(gate.asked, 1)
    let round = loader.round
    loader.serverReturned()
    XCTAssertGreaterThan(loader.round, round)
    gate.during = { loader.serverReturned() }
    _ = await loader.load(cover)
    gate.during = {}
    _ = await loader.load(cover)
    XCTAssertEqual(gate.asked, 3)
  }

  func testTheArtifactsHomeKeepsWhatItShowsAndOtherwiseUsesTheSavedCopies() {
    let network = OfflineNetwork()
    XCTAssertFalse(ArtifactHomeModel.isOffline(network, unreachable: true, away: true, loaded: true, saved: true))
    XCTAssertTrue(ArtifactHomeModel.isOffline(network, unreachable: true, away: true, loaded: false, saved: true))
    XCTAssertFalse(ArtifactHomeModel.isOffline(network, unreachable: true, away: true, loaded: false, saved: false))
    XCTAssertTrue(
      ArtifactHomeModel.isOffline(
        OfflineNetwork(reachable: false), unreachable: false, away: true, loaded: true, saved: false))
  }
}

@MainActor
private final class CoverGate {
  var asked = 0
  var during: () -> Void = {}

  func fetch(_ raw: String) async throws -> Data {
    asked += 1
    during()
    throw APIError.transport("gone")
  }
}

private actor FakeGateway {
  private(set) var asked: [String] = []
  private(set) var delays: [TimeInterval] = []
  private var next: ServerSignal? = .updating(retryAfter: 15)
  private var held: [CheckedContinuation<Void, Never>] = []
  private var asking: [CheckedContinuation<Void, Never>] = []
  private var holdsProbes = false
  private let time = FakeTime()

  nonisolated var clock: @MainActor () -> ContinuousClock.Instant { { [time] in time.now } }
  nonisolated func advance(_ seconds: TimeInterval) { time.advance(seconds) }
  var probing: Int { asking.count }
  func holdProbes() { holdsProbes = true }

  func releaseProbes() {
    let waiting = asking
    asking = []
    waiting.forEach { $0.resume() }
  }

  var sleeping: Int { held.count }

  nonisolated var probe: @Sendable (String) async -> ServerSignal? { { await self.take($0) } }
  nonisolated var sleep: @Sendable (TimeInterval) async throws -> Void { { await self.hold($0) } }

  func answer(_ signal: ServerSignal?) { next = signal }

  func wake() {
    let waiting = held
    held = []
    waiting.forEach { $0.resume() }
  }

  private func take(_ origin: String) async -> ServerSignal? {
    asked.append(origin)
    if holdsProbes { await withCheckedContinuation { asking.append($0) } }
    return next
  }

  private func hold(_ delay: TimeInterval) async {
    delays.append(delay)
    await withCheckedContinuation { held.append($0) }
    time.advance(delay)
  }
}

private final class FakeTime: @unchecked Sendable {
  private let lock = NSLock()
  private var value = ContinuousClock.now

  var now: ContinuousClock.Instant { lock.withLock { value } }
  func advance(_ seconds: TimeInterval) { lock.withLock { value += .seconds(seconds) } }
}
