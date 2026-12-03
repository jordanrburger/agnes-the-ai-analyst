import AVFoundation
import Foundation
import Speech

enum DictationFailure: Error {
  case unavailable
  case noInput
}

enum DictationAudio {
  static func activate() throws {
    let session = AVAudioSession.sharedInstance()
    try session.setCategory(.record, mode: .measurement, options: .duckOthers)
    try session.setActive(true, options: .notifyOthersOnDeactivation)
  }

  static func deactivate() {
    try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
  }
}

@MainActor
final class SystemDictationPlatform: DictationPlatform {
  func support(for language: DictationLanguage) async -> DictationSupport {
    if #available(iOS 26, *) {
      if await DictationTranscriber.supportedLocale(equivalentTo: language.locale) != nil {
        return .onDevice(.analyzer)
      }
    }
    guard let recognizer = SFSpeechRecognizer(locale: language.locale) else { return .unsupported }
    return recognizer.supportsOnDeviceRecognition ? .onDevice(.onDeviceRecognizer) : .serverOnly
  }

  func requestAccess() async -> Bool {
    guard await AVAudioApplication.requestRecordPermission() else { return false }
    return await Self.speechAuthorization() == .authorized
  }

  func makeEngine(_ route: DictationRoute, language: DictationLanguage) -> any DictationEngine {
    switch route {
    case .analyzer:
      if #available(iOS 26, *) { return AnalyzerEngine(language: language) }
      return RecognizerEngine(language: language, onDevice: true)
    case .onDeviceRecognizer:
      return RecognizerEngine(language: language, onDevice: true)
    case .serverRecognizer:
      return RecognizerEngine(language: language, onDevice: false)
    }
  }

  nonisolated private static func speechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
    await withCheckedContinuation { continuation in
      SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0) }
    }
  }
}

enum DictationTap {
  nonisolated static func install(
    on engine: AVAudioEngine, _ consume: @escaping @Sendable (AVAudioPCMBuffer) -> Void
  ) throws -> AVAudioFormat {
    let input = engine.inputNode
    let format = input.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else { throw DictationFailure.noInput }
    input.installTap(onBus: 0, bufferSize: 4096, format: format) { buffer, _ in consume(buffer) }
    return format
  }

  nonisolated static func remove(from engine: AVAudioEngine) {
    engine.inputNode.removeTap(onBus: 0)
    if engine.isRunning { engine.stop() }
  }
}

@MainActor
final class RecognizerEngine: DictationEngine {
  private let language: DictationLanguage
  private let onDevice: Bool
  private let audio = AVAudioEngine()
  private var request: SFSpeechAudioBufferRecognitionRequest?
  private var task: SFSpeechRecognitionTask?
  private var tapped = false
  private var closed = false

  init(language: DictationLanguage, onDevice: Bool) {
    self.language = language
    self.onDevice = onDevice
  }

  func prepare(progress: @escaping @MainActor (Double) -> Void) async throws {}

  func start(
    onUpdate: @escaping @MainActor (DictationUpdate) -> Void,
    onEnd: @escaping @MainActor (Bool) -> Void
  ) async throws {
    guard let recognizer = SFSpeechRecognizer(locale: language.locale), recognizer.isAvailable else {
      throw DictationFailure.unavailable
    }
    if onDevice && !recognizer.supportsOnDeviceRecognition { throw DictationFailure.unavailable }
    let request = SFSpeechAudioBufferRecognitionRequest()
    request.shouldReportPartialResults = true
    request.requiresOnDeviceRecognition = onDevice
    request.addsPunctuation = true
    request.taskHint = .dictation
    self.request = request
    do {
      try DictationAudio.activate()
      _ = try DictationTap.install(on: audio) { buffer in request.append(buffer) }
      tapped = true
      audio.prepare()
      try audio.start()
    } catch {
      close()
      throw error
    }
    task = recognizer.recognitionTask(
      with: request,
      resultHandler: Self.handler { [weak self] update, ended, failed in
        guard let self, !self.closed else { return }
        if let update { onUpdate(update) }
        if ended {
          self.close()
          onEnd(failed)
        }
      })
  }

  func finish() {
    guard !closed else { return }
    stopAudio()
    request?.endAudio()
  }

  func cancel() {
    task?.cancel()
    close()
  }

  private func stopAudio() {
    if tapped {
      DictationTap.remove(from: audio)
      tapped = false
    }
  }

  private func close() {
    guard !closed else { return }
    closed = true
    stopAudio()
    request?.endAudio()
    task = nil
    request = nil
    DictationAudio.deactivate()
  }

  nonisolated private static func handler(
    _ deliver: @escaping @MainActor (DictationUpdate?, Bool, Bool) -> Void
  ) -> @Sendable (SFSpeechRecognitionResult?, Error?) -> Void {
    { result, error in
      let text = result?.bestTranscription.formattedString
      let isFinal = result?.isFinal ?? false
      let update: DictationUpdate? = text.map { isFinal ? .final($0) : .partial($0) }
      let ended = isFinal || error != nil
      let failed = error != nil && !isFinal
      DispatchQueue.main.async { MainActor.assumeIsolated { deliver(update, ended, failed) } }
    }
  }
}

@available(iOS 26, *)
@MainActor
final class AnalyzerEngine: DictationEngine {
  private let language: DictationLanguage
  private let audio = AVAudioEngine()
  private var transcriber: DictationTranscriber?
  private var analyzer: SpeechAnalyzer?
  private var input: AsyncStream<AnalyzerInput>.Continuation?
  private var results: Task<Void, Never>?
  private var tapped = false
  private var closed = false

  init(language: DictationLanguage) {
    self.language = language
  }

  func prepare(progress: @escaping @MainActor (Double) -> Void) async throws {
    guard let locale = await DictationTranscriber.supportedLocale(equivalentTo: language.locale) else {
      throw DictationFailure.unavailable
    }
    let transcriber = DictationTranscriber(locale: locale, preset: .progressiveShortDictation)
    self.transcriber = transcriber
    guard let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) else { return }
    progress(0)
    let watcher = Task { @MainActor in
      while !Task.isCancelled {
        progress(request.progress.fractionCompleted)
        try? await Task.sleep(for: .milliseconds(250))
      }
    }
    defer { watcher.cancel() }
    try await request.downloadAndInstall()
    progress(1)
  }

  func start(
    onUpdate: @escaping @MainActor (DictationUpdate) -> Void,
    onEnd: @escaping @MainActor (Bool) -> Void
  ) async throws {
    guard let transcriber, !closed else { throw DictationFailure.unavailable }
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else {
      throw DictationFailure.unavailable
    }
    guard !closed else { throw CancellationError() }
    let analyzer = SpeechAnalyzer(modules: [transcriber])
    self.analyzer = analyzer
    let (stream, continuation) = AsyncStream.makeStream(of: AnalyzerInput.self)
    input = continuation
    results = Task { @MainActor [weak self] in
      var failed = false
      do {
        for try await result in transcriber.results {
          let text = String(result.text.characters)
          onUpdate(result.isFinal ? .final(text) : .partial(text))
        }
      } catch {
        failed = !(error is CancellationError)
      }
      guard let self, !self.closed else { return }
      self.close()
      onEnd(failed)
    }
    do {
      try DictationAudio.activate()
      _ = try DictationTap.install(on: audio, Self.feeder(to: format, continuation: continuation))
      tapped = true
      audio.prepare()
      try audio.start()
      try await analyzer.start(inputSequence: stream)
    } catch {
      cancel()
      throw error
    }
  }

  func finish() {
    guard !closed else { return }
    stopAudio()
    input?.finish()
    guard let analyzer else { return }
    Task {
      do {
        try await analyzer.finalizeAndFinishThroughEndOfInput()
      } catch {
        await analyzer.cancelAndFinishNow()
      }
    }
  }

  func cancel() {
    guard !closed else { return }
    let analyzer = self.analyzer
    results?.cancel()
    close()
    if let analyzer {
      Task { await analyzer.cancelAndFinishNow() }
    }
  }

  private func stopAudio() {
    if tapped {
      DictationTap.remove(from: audio)
      tapped = false
    }
  }

  private func close() {
    guard !closed else { return }
    closed = true
    stopAudio()
    input?.finish()
    input = nil
    results = nil
    analyzer = nil
    DictationAudio.deactivate()
  }

  nonisolated private static func feeder(
    to format: AVAudioFormat, continuation: AsyncStream<AnalyzerInput>.Continuation
  ) -> @Sendable (AVAudioPCMBuffer) -> Void {
    let converter = BufferConverter(target: format)
    return { buffer in
      guard let converted = converter.convert(buffer) else { return }
      continuation.yield(AnalyzerInput(buffer: converted))
    }
  }
}

final class BufferConverter: @unchecked Sendable {
  private let target: AVAudioFormat
  private var converter: AVAudioConverter?

  init(target: AVAudioFormat) {
    self.target = target
  }

  func convert(_ buffer: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
    if buffer.format == target { return buffer }
    if converter == nil || converter?.inputFormat != buffer.format {
      converter = AVAudioConverter(from: buffer.format, to: target)
      converter?.primeMethod = .none
    }
    guard let converter else { return nil }
    let ratio = target.sampleRate / buffer.format.sampleRate
    let capacity = AVAudioFrameCount((Double(buffer.frameLength) * ratio).rounded(.up)) + 1
    guard let output = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else { return nil }
    var consumed = false
    var error: NSError?
    converter.convert(to: output, error: &error) { _, status in
      if consumed {
        status.pointee = .noDataNow
        return nil
      }
      consumed = true
      status.pointee = .haveData
      return buffer
    }
    return error == nil && output.frameLength > 0 ? output : nil
  }
}
