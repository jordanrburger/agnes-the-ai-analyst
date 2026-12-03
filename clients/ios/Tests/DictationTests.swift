import AVFoundation
import XCTest

@testable import AgnesPhone

@MainActor
private final class FakeEngine: DictationEngine {
  var finished = 0
  var cancelled = 0
  var installSteps: [Double] = []
  var onUpdate: (@MainActor (DictationUpdate) -> Void)?
  var onEnd: (@MainActor (Bool) -> Void)?
  var suspendsStart = false
  var startCalled = false
  var startResume: CheckedContinuation<Void, Never>?

  func prepare(progress: @escaping @MainActor (Double) -> Void) async throws {
    for step in installSteps { progress(step) }
  }

  func start(
    onUpdate: @escaping @MainActor (DictationUpdate) -> Void,
    onEnd: @escaping @MainActor (Bool) -> Void
  ) async throws {
    self.onUpdate = onUpdate
    self.onEnd = onEnd
    startCalled = true
    if suspendsStart {
      await withCheckedContinuation { startResume = $0 }
    }
  }

  func finish() { finished += 1 }
  func cancel() { cancelled += 1 }
}

@MainActor
private final class FakePlatform: DictationPlatform {
  var supports: [DictationLanguage: DictationSupport] = [:]
  var access = true
  var routes: [DictationRoute] = []
  var engine = FakeEngine()

  func support(for language: DictationLanguage) async -> DictationSupport {
    supports[language] ?? .unsupported
  }

  func requestAccess() async -> Bool { access }

  func makeEngine(_ route: DictationRoute, language: DictationLanguage) -> any DictationEngine {
    routes.append(route)
    return engine
  }
}

private final class FakeClock: DictationClock {
  final class Pending: DictationTimer {
    let seconds: Double
    let action: @MainActor () -> Void
    var cancelled = false

    init(seconds: Double, action: @escaping @MainActor () -> Void) {
      self.seconds = seconds
      self.action = action
    }

    func cancel() { cancelled = true }
  }

  var pending: [Pending] = []

  func after(_ seconds: Double, _ action: @escaping @MainActor () -> Void) -> any DictationTimer {
    let timer = Pending(seconds: seconds, action: action)
    pending.append(timer)
    return timer
  }

  func armed(_ seconds: Double) -> Bool {
    pending.contains { $0.seconds == seconds && !$0.cancelled }
  }

  @MainActor func fire(_ seconds: Double) {
    for timer in pending where timer.seconds == seconds && !timer.cancelled {
      timer.cancelled = true
      timer.action()
    }
  }
}

private final class FakeAudioSession: DictationAudioSession {
  var category: AVAudioSession.Category = .playback
  var mode: AVAudioSession.Mode = .spokenAudio
  var categoryOptions: AVAudioSession.CategoryOptions = .mixWithOthers
  var failActivation = false
  var calls: [String] = []

  func setCategory(
    _ category: AVAudioSession.Category, mode: AVAudioSession.Mode, options: AVAudioSession.CategoryOptions
  ) throws {
    self.category = category
    self.mode = mode
    categoryOptions = options
    calls.append("category \(category.rawValue)")
  }

  func setActive(_ active: Bool, options: AVAudioSession.SetActiveOptions) throws {
    if active && failActivation { throw DictationFailure.noInput }
    calls.append("active \(active) \(options.contains(.notifyOthersOnDeactivation) ? "notify" : "[]")")
  }
}

@MainActor
final class DictationTests: XCTestCase {
  private var field = ""

  private func makeSettings(_ languages: [String] = ["en-US"]) -> DictationSettings {
    DictationSettings(
      defaults: UserDefaults(suiteName: "DictationTests-\(UUID().uuidString)")!, systemLanguages: languages)
  }

  private func makeSession(
    _ platform: FakePlatform, _ settings: DictationSettings, _ clock: FakeClock
  ) -> DictationSession {
    DictationSession(platform: platform, settings: settings, clock: clock)
  }

  private func start(_ session: DictationSession) async {
    await session.start(read: { self.field }, write: { self.field = $0 })?.value
  }

  func testDefaultLanguageComesFromTheFirstSystemLanguage() {
    XCTAssertEqual(DictationLanguage.preferred(from: ["cs-CZ", "en-US"]), .czech)
    XCTAssertEqual(DictationLanguage.preferred(from: ["cs"]), .czech)
    XCTAssertEqual(DictationLanguage.preferred(from: ["en-GB", "cs-CZ"]), .english)
    XCTAssertEqual(DictationLanguage.preferred(from: ["csb-PL"]), .english)
    XCTAssertEqual(DictationLanguage.preferred(from: []), .english)

    let defaults = UserDefaults(suiteName: "DictationTests-\(UUID().uuidString)")!
    let settings = DictationSettings(defaults: defaults, systemLanguages: ["cs-CZ"])
    XCTAssertEqual(settings.language, .czech)
    settings.select(.english)
    XCTAssertEqual(DictationSettings(defaults: defaults, systemLanguages: ["cs-CZ"]).language, .english)
  }

  func testPartialSegmentIsReplacedAndTypedTextIsKept() {
    var insertion = DictationInsertion()
    var text = "Hello"
    text = insertion.apply(.partial("wor"), to: text)!
    XCTAssertEqual(text, "Hello wor")
    text = insertion.apply(.partial("world"), to: text)!
    XCTAssertEqual(text, "Hello world")
    text = insertion.apply(.final("world."), to: text)!
    XCTAssertEqual(text, "Hello world.")
    text += " Then"
    text = insertion.apply(.partial("again"), to: text)!
    XCTAssertEqual(text, "Hello world. Then again")
    text = insertion.apply(.partial(""), to: text)!
    XCTAssertEqual(text, "Hello world. Then")
    text = insertion.apply(.partial("more"), to: text)!
    XCTAssertNil(insertion.apply(.partial("more text"), to: text + "!"))
  }

  func testSendingFromAskStopsTheRunningDictationAtOnce() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    let session = makeSession(platform, makeSettings(), FakeClock())
    await start(session)
    XCTAssertTrue(session.isListening)

    DictationSession.stopRunning(.messageSent)

    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(session.lastStop, .messageSent)
  }

  func testStartingADictationStopsTheOneAlreadyRunning() async {
    let first = FakePlatform()
    first.supports = [.english: .onDevice(.analyzer)]
    let second = FakePlatform()
    second.supports = [.english: .onDevice(.analyzer)]
    let conversation = makeSession(first, makeSettings(), FakeClock())
    let ask = makeSession(second, makeSettings(), FakeClock())

    await start(conversation)
    XCTAssertTrue(conversation.isListening)
    await start(ask)

    XCTAssertEqual(conversation.phase, .idle)
    XCTAssertEqual(conversation.lastStop, .otherDictation)
    XCTAssertTrue(ask.isListening)
    ask.stop(.tap)
  }

  func testEditingTheDictatedSegmentStopsDictationWithoutDuplicates() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    let session = makeSession(platform, makeSettings(), FakeClock())
    field = "Note:"

    await start(session)
    platform.engine.onUpdate?(.partial("buy milk"))
    XCTAssertEqual(field, "Note: buy milk")
    field += "!"
    session.fieldChanged(field)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(session.lastStop, .fieldEdited)
    platform.engine.onUpdate?(.partial("buy milk today"))
    XCTAssertEqual(field, "Note: buy milk!")
  }

  func testAResultAfterAnUnreportedEditStopsWithoutDuplicates() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    let session = makeSession(platform, makeSettings(), FakeClock())
    field = "Note:"

    await start(session)
    platform.engine.onUpdate?(.partial("buy milk"))
    field += "!"
    platform.engine.onUpdate?(.partial("buy milk today"))
    XCTAssertEqual(field, "Note: buy milk!")
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(session.lastStop, .fieldEdited)
  }

  func testStopDuringStartupCancelsAndNeverStartsListening() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    platform.engine.suspendsStart = true
    let clock = FakeClock()
    let session = makeSession(platform, makeSettings(), clock)

    let flow = session.start(read: { self.field }, write: { self.field = $0 })
    while !platform.engine.startCalled { await Task.yield() }
    XCTAssertEqual(session.phase, .starting)
    session.stop(.tap)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(platform.engine.finished, 0)
    XCTAssertEqual(platform.engine.cancelled, 1)

    platform.engine.startResume?.resume()
    await flow?.value
    XCTAssertEqual(session.phase, .idle)
    XCTAssertFalse(clock.armed(120))
    XCTAssertFalse(clock.armed(10))
    platform.engine.onUpdate?(.partial("late"))
    XCTAssertEqual(field, "")
  }

  func testAudioSessionIsRestoredOnlyWhenDictationAcquiredIt() throws {
    let session = FakeAudioSession()
    let lease = DictationAudioLease(session: session)
    lease.release()
    XCTAssertTrue(session.calls.isEmpty)

    try lease.acquire()
    XCTAssertEqual(session.category, .record)
    XCTAssertEqual(session.mode, .measurement)
    XCTAssertEqual(session.categoryOptions, [])
    XCTAssertEqual(session.calls.last, "active true []")
    lease.release()
    XCTAssertEqual(session.calls.suffix(2), ["active false notify", "category AVAudioSessionCategoryPlayback"])
    XCTAssertEqual(session.category, .playback)
    XCTAssertEqual(session.mode, .spokenAudio)
    XCTAssertEqual(session.categoryOptions, .mixWithOthers)
    let count = session.calls.count
    lease.release()
    XCTAssertEqual(session.calls.count, count)

    session.failActivation = true
    XCTAssertThrowsError(try lease.acquire())
    XCTAssertEqual(session.category, .playback)
    XCTAssertFalse(lease.isHeld)
    let afterFailure = session.calls.count
    lease.release()
    XCTAssertEqual(session.calls.count, afterFailure)
  }

  func testServerRecognitionIsAskedOncePerLanguage() async {
    let platform = FakePlatform()
    platform.supports = [.czech: .serverOnly, .english: .serverOnly]
    let settings = makeSettings(["cs-CZ"])
    let clock = FakeClock()
    let session = makeSession(platform, settings, clock)

    await start(session)
    XCTAssertEqual(session.phase, .askingServerConsent(.czech))
    XCTAssertTrue(platform.routes.isEmpty)
    await session.answerServerConsent(true)?.value
    XCTAssertEqual(session.phase, .listening)
    XCTAssertEqual(platform.routes, [.serverRecognizer])
    session.stop(.background)
    XCTAssertEqual(session.phase, .idle)

    await start(session)
    XCTAssertEqual(session.phase, .listening)
    XCTAssertEqual(platform.routes, [.serverRecognizer, .serverRecognizer])
    session.stop(.background)

    settings.select(.english)
    await start(session)
    XCTAssertEqual(session.phase, .askingServerConsent(.english))
    session.answerServerConsent(false)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertNil(session.notice)

    await start(session)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(session.notice, .serverDeclined(.english))
    XCTAssertEqual(platform.routes.count, 2)
  }

  func testCapFinishesGracefullyAndSilenceFollowsSpeech() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    let clock = FakeClock()
    let session = makeSession(platform, makeSettings(), clock)
    field = "Note:"

    await start(session)
    XCTAssertEqual(session.phase, .listening)
    XCTAssertTrue(clock.armed(120))
    XCTAssertTrue(clock.armed(10))

    platform.engine.onUpdate?(.partial("buy milk"))
    XCTAssertEqual(field, "Note: buy milk")
    XCTAssertTrue(clock.armed(6))
    XCTAssertFalse(clock.armed(10))

    clock.fire(120)
    XCTAssertEqual(session.phase, .finishing)
    XCTAssertEqual(session.lastStop, .cap)
    XCTAssertEqual(platform.engine.finished, 1)
    XCTAssertFalse(clock.armed(6))

    platform.engine.onUpdate?(.final("Buy milk."))
    XCTAssertEqual(field, "Note: Buy milk.")
    platform.engine.onEnd?(false)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertNil(session.notice)
    platform.engine.onUpdate?(.partial("late"))
    XCTAssertEqual(field, "Note: Buy milk.")
  }

  func testSilenceStopsAndAStuckEngineIsCancelledAfterGrace() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.onDeviceRecognizer)]
    let clock = FakeClock()
    let session = makeSession(platform, makeSettings(), clock)

    await start(session)
    clock.fire(10)
    XCTAssertEqual(session.phase, .finishing)
    XCTAssertEqual(session.lastStop, .silence)
    clock.fire(4)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(platform.engine.cancelled, 1)
  }

  func testInterruptionCancelsAndDeniedAccessShowsNotice() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    let clock = FakeClock()
    let session = makeSession(platform, makeSettings(), clock)

    await start(session)
    platform.engine.onUpdate?(.partial("hello"))
    session.stop(.interruption)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(platform.engine.finished, 0)
    XCTAssertEqual(platform.engine.cancelled, 1)
    XCTAssertEqual(field, "hello")

    platform.access = false
    await start(session)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(session.notice, .accessDenied)
  }

  func testClearingTheFieldWhileListeningStopsDictation() async {
    let platform = FakePlatform()
    platform.supports = [.english: .onDevice(.analyzer)]
    let session = makeSession(platform, makeSettings(), FakeClock())

    await start(session)
    platform.engine.onUpdate?(.partial("send this"))
    field = ""
    session.fieldChanged(field)
    XCTAssertEqual(session.phase, .idle)
    XCTAssertEqual(session.lastStop, .fieldCleared)
    platform.engine.onUpdate?(.partial("send this again"))
    XCTAssertEqual(field, "")
  }
}
