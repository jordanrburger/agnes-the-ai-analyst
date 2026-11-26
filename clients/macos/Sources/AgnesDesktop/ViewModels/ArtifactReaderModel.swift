import AgnesCore
import Foundation

public enum ReaderTarget: Equatable, Sendable {
  case artifact(id: String, pageID: String?, fragment: String?, version: Int?)
  case link(RemoteArtifactLink)
}

public struct ReaderEntry: Identifiable, Equatable, Sendable {
  public let id: Int
  public var target: ReaderTarget
  public var title: String?
  public var comment: ArtifactCommentLink?

  public var artifactID: String? {
    guard case .artifact(let id, _, _, _) = target else { return nil }
    return id
  }

  public var pageID: String? {
    guard case .artifact(_, let pageID, _, _) = target else { return nil }
    return pageID
  }

  public var pinnedVersion: Int? {
    guard case .artifact(_, _, _, let version) = target else { return nil }
    return version
  }
}

public enum ReaderFailure: Equatable, Sendable {
  case signIn
  case noAccess
  case updating
  case restarting
  case offline
  case pageMissing
  case noVersion
  case noReader
  case other

  init(_ failure: RemoteFailure) {
    switch failure {
    case .signIn: self = .signIn
    case .noAccess: self = .noAccess
    case .updating: self = .updating
    case .restarting: self = .restarting
    case .offline: self = .offline
    case .other: self = .other
    }
  }

  var message: String {
    switch self {
    case .signIn: Vocabulary.readerFailed
    case .noAccess: Vocabulary.readerNoAccess
    case .updating: Vocabulary.readerUpdating
    case .restarting: Vocabulary.readerRestarting
    case .offline: Vocabulary.readerOffline
    case .pageMissing: Vocabulary.readerPageMissing
    case .noVersion: Vocabulary.readerNoVersion
    case .noReader: Vocabulary.readerNoReader
    case .other: Vocabulary.readerFailed
    }
  }

  var retries: Bool {
    switch self {
    case .noAccess, .pageMissing, .noVersion, .noReader, .signIn: false
    case .updating, .restarting, .offline, .other: true
    }
  }
}

public enum ReaderPhase: Equatable, Sendable {
  case idle
  case loading
  case document
  case spaceIndex
  case failed(ReaderFailure)
}

private struct ResolvedTarget: Sendable {
  let id: String
  let pageID: String?
  let fragment: String?
  let version: Int?
}

private struct LoadedArtifact: Sendable {
  let info: RemoteArtifact
  let pages: [RemoteArtifactPage]
  let homeMode: String?
}

private enum LoadOutcome: Sendable {
  case document(URL, RemoteReaderPolicy, Int, String?)
  case spaceIndex(RemoteSpaceIndex)
  case failure(ReaderFailure)
}

@MainActor
public final class ArtifactReaderModel: ObservableObject {
  public static let headCheckSeconds: UInt64 = 60

  @Published public private(set) var history: [ReaderEntry] = []
  @Published public private(set) var position = 0
  @Published public private(set) var phase: ReaderPhase = .idle
  @Published public private(set) var info: RemoteArtifact?
  @Published public private(set) var pages: [RemoteArtifactPage] = []
  @Published public private(set) var documentURL: URL?
  @Published public private(set) var policy: RemoteReaderPolicy?
  @Published public private(set) var shownVersion: Int?
  @Published public private(set) var headVersion: Int?
  @Published public private(set) var attempt = 0
  @Published public private(set) var spaceTitle: String?
  @Published public private(set) var spaceGroups: [RemoteSpaceGroup] = []
  @Published public private(set) var spaceNextOffset: Int?
  @Published public private(set) var spaceLoadingMore = false
  @Published public var showsComments = false
  public let passages = PassageReader()

  public var clientProvider: (@MainActor () -> AgnesRESTClient?)?
  public var onRESTError: (@MainActor (Error, String) -> Void)?
  public var artifactsEnabled: (@MainActor () -> Bool)?
  public var onShow: (@MainActor () -> Void)?

  private var generation = 0
  private var nextEntryID = 0
  private var profile: String?
  private var readerHosts: [String: String] = [:]
  private var lastReported: String?
  private var spaceID: String?
  private var servedAttempt: Int?
  private var remintedAttempt: Int?

  public init() {}

  public var isOpen: Bool { !history.isEmpty }
  public var current: ReaderEntry? { history.indices.contains(position) ? history[position] : nil }
  public var canGoForward: Bool { position + 1 < history.count }

  public var currentPage: RemoteArtifactPage? {
    guard let pageID = current?.pageID else { return nil }
    return pages.first { $0.id == pageID }
  }

  public var title: String {
    if phase == .spaceIndex, let spaceTitle { return spaceTitle }
    return currentPage?.title ?? info?.title ?? current?.title ?? Vocabulary.artifactsUntitled
  }

  public var hasNewerVersion: Bool {
    guard current?.pinnedVersion == nil, let shownVersion, let headVersion else { return false }
    return headVersion > shownVersion
  }

  public var readerLink: URL? {
    let raw = currentPage?.readerURL ?? info?.readerURL
    guard let raw, let url = URL(string: raw), url.scheme?.lowercased() == "https" else { return nil }
    return RemoteArtifactReading.pinned(url, version: current?.pinnedVersion)
  }

  public func client() -> AgnesRESTClient? { clientProvider?() }

  public func prepare() async {
    guard let client = client() else { return }
    let profile = client.account.profile
    guard readerHosts[profile] == nil else { return }
    guard let facts = try? await client.artifactsPageData(), isCurrent(client) else { return }
    if let origin = facts.readerOrigin, let host = URL(string: origin.canonical)?.host?.lowercased() {
      readerHosts[profile] = host
    }
  }

  @discardableResult
  public func openLink(_ url: URL) -> Bool {
    guard artifactsEnabled?() ?? false, let client = client() else { return false }
    let host = readerHosts[client.account.profile]
    guard let link = ArtifactLinkScope.belongs(url, origin: client.account.originURL, readerHost: host) else {
      return false
    }
    onShow?()
    push(.link(link), title: nil, comment: link.comment, for: client)
    return true
  }

  public func open(artifactID: String, title: String?) {
    guard let client = client() else { return }
    push(.artifact(id: artifactID, pageID: nil, fragment: nil, version: nil), title: title, comment: nil, for: client)
  }

  public func showPage(_ pageID: String?) {
    guard let id = info?.id ?? current?.artifactID, let client = client() else { return }
    push(.artifact(id: id, pageID: pageID, fragment: nil, version: nil), title: info?.title, comment: nil, for: client)
  }

  public func moveCommentToPage(_ pageID: String?) {
    guard history.indices.contains(position), case .artifact(let id, _, _, _) = history[position].target else {
      return
    }
    history[position].target = .artifact(id: id, pageID: pageID, fragment: nil, version: nil)
    Task { await load() }
  }

  public func commentRevealed() {
    guard history.indices.contains(position) else { return }
    history[position].comment = nil
  }

  public func goBack() {
    guard isOpen else { return }
    guard position > 0 else {
      close()
      return
    }
    position -= 1
    Task { await load() }
  }

  public func goForward() {
    guard canGoForward else { return }
    position += 1
    Task { await load() }
  }

  public func close() {
    generation += 1
    history = []
    position = 0
    resetDocument()
    phase = .idle
    showsComments = false
    lastReported = nil
  }

  public func reload() {
    Task { await load() }
  }

  public func handle(_ navigation: RemoteReaderNavigation) {
    guard let client = client() else { return }
    switch navigation {
    case .allow, .cancel:
      break
    case .showPage(let pageID, let fragment, let version):
      guard let id = info?.id else { return }
      push(
        .artifact(id: id, pageID: pageID, fragment: fragment, version: version), title: info?.title, comment: nil,
        for: client)
    case .openArtifact(let link):
      push(.link(link), title: nil, comment: link.comment, for: client)
    case .openOutside(let url):
      WebLinkOpener.openExternal(url)
    }
  }

  public func webWillLoad(attempt loading: Int) -> Bool {
    guard loading == attempt, phase == .document else { return false }
    guard servedAttempt != loading else {
      if remintedAttempt != loading {
        remintedAttempt = loading
        let shown = shownVersion
        Task { await load(showing: shown) }
      }
      return false
    }
    servedAttempt = loading
    return true
  }

  public func webFailed(attempt failed: Int) {
    guard failed == attempt, phase == .document else { return }
    phase = .failed(.other)
  }

  public func webAnswered(attempt answered: Int, status: Int) -> Bool {
    guard answered == attempt else { return false }
    guard (200..<400).contains(status) else {
      phase = .failed(status == 404 ? .noAccess : .other)
      return false
    }
    return true
  }

  private func push(_ target: ReaderTarget, title: String?, comment: ArtifactCommentLink?, for client: AgnesRESTClient) {
    if profile != client.account.profile {
      close()
      profile = client.account.profile
    }
    if isOpen { history.removeSubrange((position + 1)...) }
    nextEntryID += 1
    history.append(ReaderEntry(id: nextEntryID, target: target, title: title, comment: comment))
    position = history.count - 1
    if comment != nil { showsComments = true }
    Task { await load() }
  }

  private func resetDocument() {
    documentURL = nil
    policy = nil
    shownVersion = nil
    headVersion = nil
    info = nil
    pages = []
    spaceTitle = nil
    spaceGroups = []
    spaceNextOffset = nil
    spaceLoadingMore = false
    spaceID = nil
  }

  public func load(showing displayed: Int? = nil) async {
    guard let entry = current, let client = client(), client.account.profile == profile else { return }
    generation += 1
    let running = generation
    attempt += 1
    let previousID = info?.id
    documentURL = nil
    policy = nil
    phase = .loading
    do {
      let resolved = try await Self.resolve(entry.target, client: client)
      guard running == generation, isCurrent(client) else { return }
      let target =
        resolved.version == nil && displayed != nil
        ? ResolvedTarget(id: resolved.id, pageID: resolved.pageID, fragment: resolved.fragment, version: displayed)
        : resolved
      if resolved.id != previousID { resetDocument() }
      if case .link = entry.target, let index = history.firstIndex(where: { $0.id == entry.id }) {
        history[index].target = .artifact(
          id: resolved.id, pageID: resolved.pageID, fragment: resolved.fragment, version: resolved.version)
      }
      let loaded = try await Self.fetch(target, client: client)
      guard running == generation, isCurrent(client) else { return }
      info = loaded.info
      pages = loaded.pages
      noteReaderHost(loaded.info.readerURL, profile: client.account.profile)
      let outcome = try await Self.outcome(target, loaded: loaded, client: client)
      guard running == generation, isCurrent(client) else { return }
      if let index = history.firstIndex(where: { $0.id == entry.id }), history[index].title == nil {
        history[index].title = loaded.info.title
      }
      apply(outcome, resolved: target, loaded: loaded)
      if lastReported != resolved.id, outcome.reportsOpen {
        lastReported = resolved.id
        Task { [weak self] in
          do {
            try await client.artifactOpened(id: resolved.id)
          } catch {
            self?.onRESTError?(error, client.account.profile)
          }
        }
      }
    } catch {
      guard running == generation, isCurrent(client), !(error is CancellationError) else { return }
      if displayed != nil, case .notFound = error as? AgnesRESTError {
        await load()
        return
      }
      onRESTError?(error, client.account.profile)
      phase = .failed(ReaderFailure(RemoteFailure.of(error)))
    }
  }

  private func apply(_ outcome: LoadOutcome, resolved: ResolvedTarget, loaded: LoadedArtifact) {
    switch outcome {
    case .document(let url, let policy, let version, let pageID):
      if pageID != resolved.pageID, let index = history.indices.contains(position) ? position : nil,
        case .artifact(let id, _, let fragment, let pinned) = history[index].target
      {
        history[index].target = .artifact(id: id, pageID: pageID, fragment: fragment, version: pinned)
      }
      documentURL = url
      self.policy = policy
      shownVersion = version
      headVersion = resolved.pageID == nil ? loaded.info.headVersion : currentPage?.headVersion
      phase = .document
    case .spaceIndex(let index):
      spaceID = resolved.id
      spaceTitle = index.title ?? loaded.info.title
      spaceGroups = index.groups
      spaceNextOffset = index.nextOffset
      shownVersion = loaded.info.headVersion
      headVersion = loaded.info.headVersion
      phase = .spaceIndex
    case .failure(let failure):
      phase = .failed(failure)
    }
  }

  public func loadMoreSpace() async {
    guard let spaceID, let offset = spaceNextOffset, !spaceLoadingMore, let client = client(), isCurrent(client)
    else { return }
    let running = generation
    spaceLoadingMore = true
    defer { if running == generation { spaceLoadingMore = false } }
    do {
      let page = try await client.spaceIndex(id: spaceID, offset: offset)
      guard running == generation, isCurrent(client), self.spaceID == spaceID else { return }
      spaceGroups = RemoteSpaceIndex.appending(page.groups, to: spaceGroups)
      spaceNextOffset = page.nextOffset
    } catch {
      guard running == generation, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
    }
  }

  public func checkHead() async {
    guard phase == .document, let id = info?.id, let client = client(), isCurrent(client) else { return }
    let running = generation
    let pageID = current?.pageID
    do {
      let head: Int?
      if let pageID {
        head = try await client.artifactPages(id: id).first { $0.id == pageID }?.headVersion
      } else {
        head = try await client.artifact(id: id).headVersion
      }
      guard running == generation, isCurrent(client), let head else { return }
      headVersion = head
    } catch {
      guard running == generation, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
    }
  }

  public func invalidate() {
    close()
    profile = nil
    readerHosts = [:]
  }

  private func isCurrent(_ client: AgnesRESTClient) -> Bool {
    clientProvider?()?.account == client.account
  }

  private func noteReaderHost(_ readerURL: String?, profile: String) {
    guard readerHosts[profile] == nil, let host = RemoteArtifactReading.readerHost(readerURL) else { return }
    readerHosts[profile] = host
  }

  private nonisolated static func resolve(_ target: ReaderTarget, client: AgnesRESTClient) async throws
    -> ResolvedTarget
  {
    switch target {
    case .artifact(let id, let pageID, let fragment, let version):
      return ResolvedTarget(id: id, pageID: pageID, fragment: fragment, version: version)
    case .link(let link):
      let id = try await client.resolveArtifactID(link.ref)
      return ResolvedTarget(id: id, pageID: link.pageID, fragment: link.fragment, version: link.version)
    }
  }

  private nonisolated static func fetch(_ target: ResolvedTarget, client: AgnesRESTClient) async throws
    -> LoadedArtifact
  {
    let id = target.id
    let wantsHome = target.pageID == nil && target.version == nil
    async let detail = client.artifact(id: id)
    async let listed = Self.pagesOrEmpty(id, client: client)
    async let mode = wantsHome ? Self.homeMode(id, client: client) : nil
    let info = try await detail
    return LoadedArtifact(info: info, pages: await listed, homeMode: await mode)
  }

  private nonisolated static func pagesOrEmpty(_ id: String, client: AgnesRESTClient) async -> [RemoteArtifactPage] {
    (try? await client.artifactPages(id: id)) ?? []
  }

  private nonisolated static func homeMode(_ id: String, client: AgnesRESTClient) async -> String? {
    try? await client.spaceHomeMode(id: id)
  }

  private nonisolated static func outcome(
    _ target: ResolvedTarget, loaded: LoadedArtifact, client: AgnesRESTClient
  ) async throws -> LoadOutcome {
    let info = loaded.info
    if target.pageID == nil, target.version == nil, loaded.homeMode == "index" {
      return .spaceIndex(try await client.spaceIndex(id: info.id))
    }
    var page: RemoteArtifactPage?
    if let ref = target.pageID {
      page = loaded.pages.first { $0.id == ref }
      if page == nil {
        switch try await client.lookUpPage(artifactID: info.id, ref: ref) {
        case .home: page = nil
        case .missing: return .failure(.pageMissing)
        case .page(let id):
          let refreshed = try await client.artifactPages(id: info.id)
          guard let found = refreshed.first(where: { $0.id == id }) else { return .failure(.pageMissing) }
          page = found
        }
      }
    }
    guard let readerURL = info.readerURL, RemoteArtifactReading.readerHost(readerURL) != nil else {
      return .failure(.noReader)
    }
    guard let version = target.version ?? (page == nil ? info.headVersion : page?.headVersion) else {
      return .failure(.noVersion)
    }
    let code = try await client.embedCode(artifactID: info.id, version: version, pageID: page?.id)
    guard
      let url = RemoteArtifactReading.embedURL(
        readerURL: readerURL, version: version, pageID: page?.id, code: code, fragment: target.fragment)
    else { return .failure(.other) }
    let policy = RemoteReaderPolicy(readerURL: readerURL, initial: url, origin: client.account.originURL)
    return .document(url, policy, version, page?.id)
  }
}

extension LoadOutcome {
  fileprivate var reportsOpen: Bool {
    switch self {
    case .document, .spaceIndex: true
    case .failure: false
    }
  }
}
