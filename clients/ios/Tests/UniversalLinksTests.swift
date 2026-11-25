import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class FakeLinkSurface: LinkSurface {
  var covered = false
  private(set) var questions: [LinkQuestion] = []
  private(set) var browsed: [URL] = []
  private(set) var uncovered = 0
  private var answer: (@MainActor (LinkAnswer) -> Void)?

  var asking: Bool { answer != nil }

  func ask(_ question: LinkQuestion, answer: @escaping @MainActor (LinkAnswer) -> Void) {
    questions.append(question)
    self.answer = answer
  }

  func withdraw() { answer = nil }

  func uncover() {
    uncovered += 1
    covered = false
  }

  func browse(_ url: URL) { browsed.append(url) }

  func reply(_ chosen: LinkAnswer) {
    let answer = answer
    self.answer = nil
    answer?(chosen)
  }
}

@MainActor
final class LinkResolver {
  var routes: [String: Result<ArtifactRoute, APIError>] = [:]
  var held: Set<String> = []
  private(set) var asked: [String] = []
  private var waiting: [String: CheckedContinuation<Void, Never>] = [:]

  func resolve(_ link: ArtifactLink) async throws -> ArtifactRoute {
    guard case .share(let share) = link.ref else { throw APIError.invalidResponse }
    asked.append(share)
    if held.contains(share) { await withCheckedContinuation { waiting[share] = $0 } }
    var route = try (routes[share] ?? .success(ArtifactRoute(id: "art_\(share)", title: share))).get()
    route.pageID = link.pageID
    route.version = link.version
    route.comment = link.comment
    return route
  }

  func isWaiting(_ share: String) -> Bool { waiting[share] != nil }

  func release(_ share: String) {
    held.remove(share)
    waiting.removeValue(forKey: share)?.resume()
  }
}

@MainActor
final class UniversalLinksTests: XCTestCase {
  private let originA = "https://a.invalid"
  private let originB = "https://b.invalid"
  private let reader = "https://reader.invalid"

  private struct Harness {
    let model: AppModel
    let surface: FakeLinkSurface
    let resolver: LinkResolver
    let store: FakeAccountStore
    let clock: TestClock
  }

  private func session(_ origin: String, token: String = "tok") -> AuthSession {
    AuthSession(
      origin: origin, token: "\(token)-\(origin)", tokenID: "\(token)-\(origin)", email: "a@example.com",
      expiresAt: nil)
  }

  private func makeHarness(
    accounts: [String], readers: [String: String], locked: Bool = false, active: Bool = true
  ) -> Harness {
    let store = FakeAccountStore(sessions: accounts.map { session($0) }, selected: accounts.first)
    store.locked = locked
    let surface = FakeLinkSurface()
    let resolver = LinkResolver()
    let clock = TestClock()
    let push = PushRegistrar(
      system: FakePushSystem(status: .denied), makeBackend: { _ in FakePushBackend() }, store: FakePushStore(),
      environment: "sandbox", defaults: UserDefaults(suiteName: "UniversalLinksTests-\(UUID().uuidString)")!,
      sleep: { _ in })
    let model = AppModel(
      push: push, reconciler: NotificationReconciler(tray: FakeTray()), accounts: store,
      teardown: { _, _ in TeardownResult(confirmed: true) },
      needsYouBackend: { _ in FakeNeedsYouBackend(newCount: 0) },
      readerOrigin: { api in .found(readers[api.origin.absoluteString].flatMap { URL(string: $0) }) },
      pendingUnregisters: FakePendingStore(),
      links: UniversalLinks(
        surface: surface, hosts: ["reader.invalid"], resolve: { link, _ in try await resolver.resolve(link) },
        now: { clock.date }))
    model.sceneActive = active
    return Harness(model: model, surface: surface, resolver: resolver, store: store, clock: clock)
  }

  private func link(_ path: String) -> URL { URL(string: "\(reader)\(path)")! }

  private func eventually(_ condition: () -> Bool) async -> Bool {
    let deadline = Date().addingTimeInterval(5)
    while Date() < deadline {
      if condition() { return true }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    return condition()
  }

  private func settle() async {
    for _ in 0..<50 { try? await Task.sleep(nanoseconds: 1_000_000) }
  }

  private func shown(_ model: AppModel) -> [String] { model.path.compactMap { $0.reader?.id } }

  func testALinkTappedWhileThePhoneIsLockedOpensOnceTheAccountsCanBeRead() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader], locked: true, active: false)
    h.model.links.receive(link("/p/s1"))
    await settle()
    XCTAssertTrue(h.resolver.asked.isEmpty)
    XCTAssertTrue(h.surface.questions.isEmpty)

    h.store.locked = false
    h.model.sceneActive = true
    h.model.resumeIfLocked()

    let opened = await eventually { self.shown(h.model) == ["art_s1"] }
    XCTAssertTrue(opened)
    XCTAssertEqual(h.model.tab, .agents)
    XCTAssertFalse(h.model.links.isHolding)
  }

  func testTheNewestLinkCancelsTheOlderOneEvenWhenTheOlderAnswersLater() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    h.resolver.held = ["old"]
    h.model.links.receive(link("/p/old"))
    let waiting = await eventually { h.resolver.isWaiting("old") }
    XCTAssertTrue(waiting)

    h.model.links.receive(link("/p/new"))
    let opened = await eventually { self.shown(h.model) == ["art_new"] }
    XCTAssertTrue(opened)
    h.resolver.release("old")
    await settle()

    XCTAssertEqual(shown(h.model), ["art_new"])
    XCTAssertTrue(h.surface.browsed.isEmpty)
  }

  func testSigningOutDropsALinkThatIsStillOpening() async {
    let h = makeHarness(accounts: [originA, originB], readers: [originA: reader])
    h.resolver.held = ["s1"]
    h.resolver.routes["s1"] = .failure(.server(status: 404, code: "not_found", message: nil))
    h.model.links.receive(link("/p/s1"))
    let waiting = await eventually { h.resolver.isWaiting("s1") }
    XCTAssertTrue(waiting)

    await h.model.signOut()
    h.resolver.release("s1")
    await settle()

    XCTAssertFalse(h.model.links.isHolding)
    XCTAssertTrue(h.surface.browsed.isEmpty)
    XCTAssertTrue(h.surface.questions.isEmpty)
    XCTAssertTrue(shown(h.model).isEmpty)
  }

  func testALinkOfNoAccountOffersTheBrowserAndOpensAfterASignIn() async {
    let h = makeHarness(accounts: [], readers: [originB: reader])
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually { h.surface.questions == [.noAccount(offersSignIn: true)] }
    XCTAssertTrue(asked)
    h.surface.reply(.signIn)
    XCTAssertTrue(h.model.links.awaitingSignIn)
    h.model.sceneActive = false
    h.model.sceneActive = true
    await settle()
    XCTAssertEqual(h.surface.questions.count, 1)

    h.model.adopt(session(originB))

    let opened = await eventually { self.shown(h.model) == ["art_s1"] }
    XCTAssertTrue(opened)
  }

  func testClosingTheSignInDropsTheLinkAndAnOldLinkExpires() async {
    let h = makeHarness(accounts: [originA], readers: [:])
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually { h.surface.questions.count == 1 }
    XCTAssertTrue(asked)
    h.surface.reply(.signIn)
    XCTAssertTrue(h.model.addingServer)
    h.model.addingServer = false
    XCTAssertFalse(h.model.links.isHolding)

    h.model.links.receive(link("/p/s2"))
    let again = await eventually { h.surface.questions.count == 2 }
    XCTAssertTrue(again)
    h.surface.reply(.signIn)
    h.clock.date += UniversalLinks.lifetime + 1
    h.model.adopt(session(originB))
    await settle()
    XCTAssertFalse(h.model.links.isHolding)
    XCTAssertEqual(h.surface.questions.count, 2)
  }

  func testALinkOfSeveralAccountsAsksWhichOne() async {
    let h = makeHarness(accounts: [originA, originB], readers: [originA: reader, originB: reader])
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually { h.surface.questions == [.choose([self.originA, self.originB])] }
    XCTAssertTrue(asked)

    h.surface.reply(.account(originB))

    let opened = await eventually { self.shown(h.model) == ["art_s1"] }
    XCTAssertTrue(opened)
    XCTAssertEqual(h.model.session?.origin, originB)
  }

  func testADeniedLinkGoesToTheBrowserMarkedSoItStaysThere() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    h.resolver.routes["s1"] = .failure(.server(status: 403, code: nil, message: nil))
    h.model.links.receive(link("/p/s1/review?v=2#rv-thread-t1"))

    let left = await eventually { !h.surface.browsed.isEmpty }
    XCTAssertTrue(left)
    XCTAssertEqual(h.surface.browsed, [link("/p/s1/review?v=2&reader=once#rv-thread-t1")])
    XCTAssertFalse(h.model.links.isHolding)
  }

  func testAFailedConnectionNeverBouncesAndCanBeTriedAgain() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    h.resolver.routes["s1"] = .failure(.transport("offline"))
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually { h.surface.questions == [.unreachable(APIError.transport("").userMessage)] }
    XCTAssertTrue(asked)
    XCTAssertTrue(h.surface.browsed.isEmpty)

    h.resolver.routes["s1"] = nil
    h.surface.reply(.tryAgain)

    let opened = await eventually { self.shown(h.model) == ["art_s1"] }
    XCTAssertTrue(opened)
  }

  func testARejectedSignInKeepsTheLinkForTheNextSignIn() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    h.resolver.routes["s1"] = .failure(.unauthorized)
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually {
      h.surface.questions == [.signInAgain(origin: self.originA, offersSignIn: true)]
    }
    XCTAssertTrue(asked)
    XCTAssertNil(h.model.session)

    h.surface.reply(.signIn)
    h.resolver.routes["s1"] = nil
    h.model.adopt(session(originA, token: "renewed"))

    let opened = await eventually { self.shown(h.model) == ["art_s1"] }
    XCTAssertTrue(opened)
  }

  func testTheArtifactOnScreenKeepsItsReaderUnlessAnotherVersionIsAsked() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    let onScreen = ReaderHandle()
    onScreen.artifactID = "art_s1"
    onScreen.origin = originA
    var landed: [ArtifactRoute] = []
    onScreen.land = { landed.append($0) }
    h.model.links.appeared(onScreen)

    h.model.links.receive(link("/p/s1/pages/ap_2#rv-thread-t1"))
    let delivered = await eventually { landed.count == 1 }
    XCTAssertTrue(delivered)
    XCTAssertEqual(landed.first?.pageID, "ap_2")
    XCTAssertEqual(landed.first?.comment, .thread("t1"))
    XCTAssertTrue(shown(h.model).isEmpty)

    h.model.links.receive(link("/p/s1/v/3"))
    let pushed = await eventually { self.shown(h.model) == ["art_s1"] }
    XCTAssertTrue(pushed)
    XCTAssertEqual(landed.count, 1)
  }

  func testAnOpenSheetIsLeftOnlyWhenThePersonSaysSo() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    h.model.path = [.agent(AgentRoute(slug: "analyst", name: "Analyst"))]
    h.surface.covered = true
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually { h.surface.questions == [.leave(title: "s1")] }
    XCTAssertTrue(asked)
    h.surface.reply(.cancel)
    XCTAssertEqual(h.surface.uncovered, 0)
    XCTAssertTrue(shown(h.model).isEmpty)
    XCTAssertFalse(h.model.links.isHolding)

    h.model.links.receive(link("/p/s1"))
    let again = await eventually { h.surface.questions.count == 2 }
    XCTAssertTrue(again)
    h.surface.reply(.open)
    XCTAssertEqual(h.surface.uncovered, 1)
    XCTAssertEqual(shown(h.model), ["art_s1"])
    XCTAssertEqual(h.model.path.first?.agentSlug, "analyst")
  }

  func testSwitchingServersForALinkAsksBeforeItDropsAnUnsentMessage() async {
    let h = makeHarness(accounts: [originA, originB], readers: [originB: reader])
    let slot = h.model.drafts.open("s1")
    h.model.drafts.save(DraftStore.Entry(text: "half a message", unconfirmed: false), for: "s1", owner: slot.owner)
    h.model.links.receive(link("/p/s1"))
    let asked = await eventually { h.surface.questions == [.leave(title: "s1")] }
    XCTAssertTrue(asked)
    h.surface.reply(.cancel)
    XCTAssertEqual(h.model.session?.origin, originA)
    XCTAssertEqual(h.model.drafts.open("s1").restored?.text, "half a message")

    h.model.links.receive(link("/p/s1"))
    let again = await eventually { h.surface.questions.count == 2 }
    XCTAssertTrue(again)
    h.surface.reply(.open)
    XCTAssertEqual(h.model.session?.origin, originB)
    XCTAssertEqual(shown(h.model), ["art_s1"])
  }

  func testOnlyAnArtifactLinkOfAnAssociatedHostNavigates() async {
    let h = makeHarness(accounts: [originA], readers: [originA: reader])
    for raw in [
      "com.keboola.agnes.ios://p/s1", "http://reader.invalid/p/s1", "https://elsewhere.invalid/p/s1",
      "https://user@reader.invalid/p/s1", "https://reader.invalid:8443/p/s1",
    ] {
      h.model.links.receive(URL(string: raw)!)
      XCTAssertFalse(h.model.links.isHolding, raw)
    }
    h.model.links.receive(link("/p/s1?utm_source=mail"))
    h.model.links.receive(link("/p/s1?utm_source=mail"))
    let left = await eventually { h.surface.browsed == [self.link("/p/s1?utm_source=mail&reader=once")] }
    XCTAssertTrue(left)
    XCTAssertTrue(h.resolver.asked.isEmpty)
    XCTAssertEqual(BrowserLink.marked(link("/p/s1?reader=1")), link("/p/s1?reader=once"))
  }
}
