import AgnesCore
import Foundation
import Observation

@MainActor
@Observable
final class OfflineFallback {
  enum Answer: Equatable {
    case show
    case keepSaved
    case stale
  }

  struct Online: Equatable {
    let url: URL
    let attempt: Int
  }

  let opening = OfflineOpening()
  private(set) var content: OfflineContent?
  private(set) var index: OfflineSpaceIndex?
  private(set) var reader: OfflineReader?
  private(set) var online: Online?
  @ObservationIgnored private var openTask: Task<Void, Never>?
  @ObservationIgnored private var work: (attempt: Int, task: Task<Void, Never>)?
  @ObservationIgnored private var holders = 0
  @ObservationIgnored private var library: OfflineLibrary?
  @ObservationIgnored private var artifactID = ""
  @ObservationIgnored private var origin = ""
  @ObservationIgnored private var pageID: String?
  @ObservationIgnored private var pinned: Int?
  @ObservationIgnored private var timer: Task<Void, Never>?
  @ObservationIgnored private(set) var check: Task<Void, Never>?
  @ObservationIgnored private var confirming = false
  @ObservationIgnored private let sleep: @Sendable (Duration) async -> Void
  @ObservationIgnored private let makeReader: @MainActor () -> OfflineReader
  @ObservationIgnored var onSaved: () -> Void = {}

  init(
    sleep: @escaping @Sendable (Duration) async -> Void = { try? await Task.sleep(for: $0) },
    makeReader: (@MainActor () -> OfflineReader)? = nil
  ) {
    self.sleep = sleep
    self.makeReader = makeReader ?? { OfflineReader() }
  }

  var showsSaved: Bool { content != nil || index != nil }

  func begin(
    _ library: OfflineLibrary?, artifactID: String, origin: String?, pageID: String?, pinned: Int?, patient: Bool
  ) async -> Int {
    timer?.cancel()
    work?.task.cancel()
    online = nil
    drop()
    confirming = false
    let attempt = opening.start()
    self.library = origin == nil ? nil : library
    self.artifactID = artifactID
    self.origin = origin ?? ""
    self.pageID = pageID
    self.pinned = pinned
    await self.library?.ready(self.origin)
    guard opening.isWaiting(attempt), let library = self.library, copy != nil else { return attempt }
    if !library.isRecent(artifactID, origin: self.origin) { verify(attempt) }
    guard !patient else { return attempt }
    let sleep = sleep
    timer = Task { [weak self] in
      await sleep(OfflineOpening.patience)
      guard !Task.isCancelled, let self else { return }
      self.opening.timedOut(attempt, copy: self.copy)
      self.present()
    }
    return attempt
  }

  func ask(_ url: URL, attempt: Int) {
    if attempt == opening.attempt { online = Online(url: url, attempt: attempt) }
  }

  func forgetOnline() { online = nil }

  func run(_ attempt: Int, _ body: @escaping @MainActor () async -> Void) -> Task<Void, Never> {
    let task = Task { await body() }
    if attempt == opening.attempt {
      work = (attempt, task)
    } else {
      task.cancel()
    }
    return task
  }

  func leave(_ attempt: Int) {
    guard let work, work.attempt == attempt, attempt == opening.attempt, !showsSaved else { return }
    work.task.cancel()
  }

  func hold() { holders += 1 }

  func release() {
    holders -= 1
    DispatchQueue.main.async { [self] in
      if holders <= 0 { close() }
    }
  }

  func openReader(
    fragment: String?, instance: URL, passages: PassageReader? = nil, onPassage: @escaping (String) -> Void = { _ in },
    onLink: @escaping (OfflineLink) -> Void
  ) {
    guard let reader, let content else { return }
    reader.instance = instance
    if openTask == nil { reader.passages = passages }
    reader.onPassage = onPassage
    reader.onLink = onLink
    guard openTask == nil else { return }
    openTask = Task { await reader.open(content, fragment: fragment) }
  }

  private var copy: OfflineCopy? {
    guard let library, let copy = library.copy(artifactID, origin: origin),
      copy.manifest.shows(pageID: pageID),
      pinned == nil || pinned == copy.manifest.document(pageID: pageID)?.version
    else { return nil }
    return copy
  }

  private func verify(_ attempt: Int) {
    guard let library else { return }
    let artifactID = artifactID
    let origin = origin
    check = Task { [weak self] in
      let outcome = await library.verify(artifactID, origin: origin)
      guard let self, !Task.isCancelled, self.opening.attempt == attempt else { return }
      self.opening.checked(attempt, outcome)
      self.settle()
    }
  }

  func answered(_ attempt: Int) -> Answer {
    guard attempt == opening.attempt else { return .stale }
    let waiting = opening.isWaiting(attempt)
    opening.loaded(attempt)
    if waiting || opening.phase == .online { return .show }
    online = nil
    return .keepSaved
  }

  func failed(_ attempt: Int, _ error: Error) -> Bool {
    guard attempt == opening.attempt else { return showsSaved }
    if case APIError.server(let status, let code, _) = error, status == 403 || status == 404 {
      refused(attempt, definitive: code != nil)
      return false
    }
    switch OfflineFailure.of(error) {
    case .unavailable, .rateLimited, .unreadable: fallBack(attempt)
    default: opening.loaded(attempt)
    }
    return showsSaved
  }

  func readerAnswered(_ attempt: Int, status: Int, signIn: Bool) -> Bool {
    guard attempt == opening.attempt else { return showsSaved }
    online = nil
    if status >= 500 || status == 429 || status == 408 {
      fallBack(attempt)
      return showsSaved
    }
    refused(attempt, definitive: !signIn)
    return false
  }

  private func refused(_ attempt: Int, definitive: Bool) {
    guard let library, library.copy(artifactID, origin: origin) != nil else {
      opening.loaded(attempt)
      return
    }
    if definitive {
      opening.denied(attempt)
      confirming = true
      settle()
    } else {
      opening.loaded(attempt)
    }
    let artifactID = artifactID
    let origin = origin
    check = Task { [weak self] in
      if definitive { await library.suspend(artifactID, origin: origin) }
      let outcome = await library.verify(artifactID, origin: origin)
      guard let self, !Task.isCancelled, self.opening.attempt == attempt else { return }
      self.confirming = false
      self.opening.checked(attempt, outcome)
      self.reassess()
    }
  }

  func fallBack(_ attempt: Int) {
    opening.unavailable(attempt, copy: copy)
    present()
  }

  func showPage(_ pageID: String?, pinned: Int? = nil) -> Bool {
    guard opening.savedCopyID != nil else { return false }
    if pageID == nil, pinned == nil, let list = library?.index(artifactID, origin: origin) {
      self.pageID = nil
      self.pinned = nil
      closeReader()
      reader = nil
      content = nil
      index = list
      return true
    }
    if index != nil, content == nil {
      guard let next = library?.content(artifactID, pageID: pageID, origin: origin),
        pinned == nil || pinned == next.document.version
      else { return false }
      self.pageID = pageID
      self.pinned = pinned
      index = nil
      replace(next)
      return true
    }
    guard let content, let document = content.manifest.document(pageID: pageID),
      pinned == nil || pinned == document.version
    else { return false }
    guard content.document.pageID != pageID else {
      self.pageID = pageID
      self.pinned = pinned
      return true
    }
    guard let library, let next = library.content(artifactID, pageID: pageID, origin: origin),
      pinned == nil || pinned == next.document.version
    else { return false }
    self.pageID = pageID
    self.pinned = pinned
    replace(next)
    return true
  }

  func reassess() {
    guard let library else { return }
    library.tick(origin)
    opening.copyChanged(to: library.copy(artifactID, origin: origin), showing: pageID)
    if !confirming { opening.recovered(to: copy) }
    settle()
    present()
  }

  func retryReader() {
    guard let content else { return }
    replace(content)
  }

  func close() {
    timer?.cancel()
    check?.cancel()
    work?.task.cancel()
    online = nil
    confirming = false
    onSaved = {}
    opening.stop()
    drop()
  }

  private func present() {
    guard opening.savedCopyID != nil, !showsSaved, let library else { return }
    if pageID == nil, let index = library.index(artifactID, origin: origin) {
      self.index = index
      onSaved()
      return
    }
    guard let next = library.content(artifactID, pageID: pageID, origin: origin) else {
      opening.denied(opening.attempt)
      return
    }
    replace(next)
    library.opened(artifactID, origin: origin)
    onSaved()
  }

  private func replace(_ next: OfflineContent) {
    closeReader()
    reader = makeReader()
    content = next
  }

  private func settle() {
    if opening.savedCopyID == nil { drop() }
  }

  private func drop() {
    closeReader()
    reader = nil
    content = nil
    index = nil
  }

  private func closeReader() {
    openTask?.cancel()
    openTask = nil
    reader?.close()
  }
}
