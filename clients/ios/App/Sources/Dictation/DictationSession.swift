import Foundation
import Observation

enum DictationRoute: Equatable, Sendable {
  case analyzer
  case onDeviceRecognizer
  case serverRecognizer
}

enum DictationSupport: Equatable, Sendable {
  case onDevice(DictationRoute)
  case serverOnly
  case unsupported
}

@MainActor
protocol DictationEngine: AnyObject {
  func prepare(progress: @escaping @MainActor (Double) -> Void) async throws
  func start(
    onUpdate: @escaping @MainActor (DictationUpdate) -> Void,
    onEnd: @escaping @MainActor (Bool) -> Void
  ) async throws
  func finish()
  func cancel()
}

@MainActor
protocol DictationPlatform: AnyObject {
  func support(for language: DictationLanguage) async -> DictationSupport
  func requestAccess() async -> Bool
  func makeEngine(_ route: DictationRoute, language: DictationLanguage) -> any DictationEngine
}

protocol DictationTimer {
  func cancel()
}

extension Task: DictationTimer {}

protocol DictationClock {
  func after(_ seconds: Double, _ action: @escaping @MainActor () -> Void) -> any DictationTimer
}

struct TaskClock: DictationClock {
  func after(_ seconds: Double, _ action: @escaping @MainActor () -> Void) -> any DictationTimer {
    Task { @MainActor in
      try? await Task.sleep(for: .seconds(seconds))
      if !Task.isCancelled { action() }
    }
  }
}

struct DictationLimits: Equatable, Sendable {
  var cap: Double = 120
  var silenceBeforeSpeech: Double = 10
  var silenceAfterSpeech: Double = 6
  var finishGrace: Double = 4
}

enum DictationStopReason: Equatable, Sendable {
  case tap
  case silence
  case cap
  case background
  case interruption
  case accountChange
  case leftScreen
  case fieldCleared
  case fieldEdited
  case otherDictation
  case messageSent

  var finishesGracefully: Bool {
    self == .tap || self == .silence || self == .cap
  }
}

@MainActor
@Observable
final class DictationSession {
  enum Phase: Equatable {
    case idle
    case checking
    case askingServerConsent(DictationLanguage)
    case installing(DictationLanguage, Double)
    case starting
    case listening
    case finishing
  }

  enum Notice: Equatable {
    case accessDenied
    case unsupported(DictationLanguage)
    case serverDeclined(DictationLanguage)
    case failed
  }

  private(set) var phase: Phase = .idle
  var notice: Notice?
  private(set) var lastStop: DictationStopReason?

  @ObservationIgnored private let platform: any DictationPlatform
  @ObservationIgnored private let settings: DictationSettings
  @ObservationIgnored private let clock: any DictationClock
  @ObservationIgnored private let limits: DictationLimits
  @ObservationIgnored private var run = 0
  @ObservationIgnored private var engine: (any DictationEngine)?
  @ObservationIgnored private var insertion = DictationInsertion()
  @ObservationIgnored private var read: () -> String = { "" }
  @ObservationIgnored private var write: (String) -> Void = { _ in }
  @ObservationIgnored private var lastWritten: String?
  @ObservationIgnored private var heard = false
  @ObservationIgnored private var capTimer: (any DictationTimer)?
  @ObservationIgnored private var silenceTimer: (any DictationTimer)?
  @ObservationIgnored private var graceTimer: (any DictationTimer)?
  @ObservationIgnored private var flow: Task<Void, Never>?
  private static weak var running: DictationSession?

  static func stopRunning(_ reason: DictationStopReason) {
    running?.stop(reason)
  }

  init(
    platform: any DictationPlatform, settings: DictationSettings, clock: any DictationClock = TaskClock(),
    limits: DictationLimits = DictationLimits()
  ) {
    self.platform = platform
    self.settings = settings
    self.clock = clock
    self.limits = limits
  }

  var isActive: Bool { phase != .idle }

  var isListening: Bool { phase == .starting || phase == .listening || phase == .finishing }

  func toggle(read: @escaping () -> String, write: @escaping (String) -> Void) {
    if phase == .idle {
      start(read: read, write: write)
    } else {
      stop(.tap)
    }
  }

  @discardableResult
  func start(read: @escaping () -> String, write: @escaping (String) -> Void) -> Task<Void, Never>? {
    guard phase == .idle else { return nil }
    if let other = Self.running, other !== self { other.stop(.otherDictation) }
    Self.running = self
    run += 1
    let run = run
    notice = nil
    lastStop = nil
    self.read = read
    self.write = write
    insertion = DictationInsertion()
    lastWritten = nil
    heard = false
    let language = settings.language
    phase = .checking
    let flow = Task { await self.route(run, language) }
    self.flow = flow
    return flow
  }

  @discardableResult
  func answerServerConsent(_ allowed: Bool) -> Task<Void, Never>? {
    guard case .askingServerConsent(let language) = phase else { return nil }
    settings.setServerConsent(allowed, for: language)
    guard allowed else {
      end(run, notice: nil)
      return nil
    }
    phase = .checking
    let run = run
    let flow = Task { await self.open(run, .serverRecognizer, language) }
    self.flow = flow
    return flow
  }

  func dismissServerConsent() {
    guard case .askingServerConsent = phase else { return }
    end(run, notice: nil)
  }

  func stop(_ reason: DictationStopReason) {
    switch phase {
    case .idle:
      return
    case .listening where reason.finishesGracefully:
      lastStop = reason
      phase = .finishing
      cancelTimers()
      let run = run
      graceTimer = clock.after(limits.finishGrace) { [weak self] in
        self?.end(run, notice: nil)
      }
      engine?.finish()
    case .finishing where reason == .silence || reason == .cap:
      return
    default:
      lastStop = reason
      end(run, notice: nil)
    }
  }

  func fieldChanged(_ text: String) {
    guard isListening, text != lastWritten else { return }
    if text.isEmpty {
      stop(.fieldCleared)
    } else if !insertion.tracks(text) {
      stop(.fieldEdited)
    }
  }

  private func current(_ run: Int) -> Bool {
    run == self.run && phase != .idle
  }

  private func route(_ run: Int, _ language: DictationLanguage) async {
    let support = await platform.support(for: language)
    guard current(run) else { return }
    switch support {
    case .onDevice(let route):
      await open(run, route, language)
    case .serverOnly:
      switch settings.serverConsent(for: language) {
      case .some(true):
        await open(run, .serverRecognizer, language)
      case .some(false):
        end(run, notice: .serverDeclined(language))
      case .none:
        phase = .askingServerConsent(language)
      }
    case .unsupported:
      end(run, notice: .unsupported(language))
    }
  }

  private func open(_ run: Int, _ route: DictationRoute, _ language: DictationLanguage) async {
    let granted = await platform.requestAccess()
    guard current(run) else { return }
    guard granted else {
      end(run, notice: .accessDenied)
      return
    }
    let engine = platform.makeEngine(route, language: language)
    self.engine = engine
    do {
      try await engine.prepare { [weak self] fraction in
        guard let self, self.current(run), self.phase == .checking || self.isInstalling else { return }
        self.phase = .installing(language, min(max(fraction, 0), 1))
      }
      guard current(run) else {
        engine.cancel()
        return
      }
      phase = .starting
      try await engine.start(
        onUpdate: { [weak self] update in self?.receive(update, run: run) },
        onEnd: { [weak self] failed in self?.engineEnded(failed: failed, run: run) }
      )
      guard current(run), phase == .starting else {
        engine.cancel()
        return
      }
      phase = .listening
      capTimer = clock.after(limits.cap) { [weak self] in
        guard let self, self.current(run) else { return }
        self.stop(.cap)
      }
      if silenceTimer == nil { armSilence(run) }
    } catch {
      guard current(run) else { return }
      end(run, notice: .failed)
    }
  }

  private var isInstalling: Bool {
    if case .installing = phase { return true }
    return false
  }

  private func receive(_ update: DictationUpdate, run: Int) {
    guard current(run), isListening else { return }
    guard let updated = insertion.apply(update, to: read()) else {
      stop(.fieldEdited)
      return
    }
    lastWritten = updated
    write(updated)
    heard = true
    if phase == .listening { armSilence(run) }
  }

  private func armSilence(_ run: Int) {
    silenceTimer?.cancel()
    silenceTimer = clock.after(heard ? limits.silenceAfterSpeech : limits.silenceBeforeSpeech) { [weak self] in
      guard let self, self.current(run) else { return }
      self.stop(.silence)
    }
  }

  private func engineEnded(failed: Bool, run: Int) {
    guard current(run) else { return }
    end(run, notice: failed && (phase == .listening || phase == .starting) ? .failed : nil)
  }

  private func cancelTimers() {
    capTimer?.cancel()
    capTimer = nil
    silenceTimer?.cancel()
    silenceTimer = nil
  }

  private func end(_ run: Int, notice: Notice?) {
    guard current(run) else { return }
    cancelTimers()
    graceTimer?.cancel()
    graceTimer = nil
    flow?.cancel()
    flow = nil
    let engine = self.engine
    self.engine = nil
    engine?.cancel()
    insertion.commit()
    self.run += 1
    phase = .idle
    self.notice = notice
  }
}
