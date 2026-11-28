import AgnesCore
import Observation
import SwiftUI
import UIKit

enum ArtifactLinkRef: Equatable, Sendable {
  case id(String)
  case share(String)
  case words(String)
}

enum CommentLink: Hashable, Sendable {
  case list
  case thread(String)
  case reply(String)

  static func inFragment(_ fragment: String?) -> CommentLink? {
    guard let fragment else { return nil }
    for (prefix, make) in [("rv-thread-", CommentLink.thread), ("rv-reply-", CommentLink.reply)]
    where fragment.hasPrefix(prefix) {
      let id = String(fragment.dropFirst(prefix.count))
      return ArtifactLink.isToken(id) ? make(id) : nil
    }
    return nil
  }
}

enum LinkedPage: Equatable, Sendable {
  case home
  case page(String)
  case missing

  static func resolve(
    _ ref: String, listed: [String], lookup: () async throws -> LinkedPage
  ) async throws -> LinkedPage {
    if ref == "home" { return .home }
    if listed.contains(ref) { return .page(ref) }
    do {
      let found = try await lookup()
      guard case .page(let id) = found else { return found }
      guard listed.contains(id) else { throw APIError.invalidResponse }
      return found
    } catch APIError.server(404, "not_found", _) {
      return .missing
    }
  }
}

struct ArtifactLink: Equatable, Sendable {
  let ref: ArtifactLinkRef
  var pageID: String?
  var fragment: String?
  var version: Int?
  var comment: CommentLink?

  func landing(on page: LinkedPage) throws -> ArtifactLink {
    var landed = self
    switch page {
    case .home: landed.pageID = nil
    case .page(let id): landed.pageID = id
    case .missing:
      guard comment != nil else { throw APIError.server(status: 404, code: "not_found", message: nil) }
      landed = ArtifactLink(ref: ref, comment: comment)
    }
    return landed
  }

  private static let notIDs: Set<String> = ["handoff", "design-systems", "open"]

  static func classify(_ url: URL, origin: URL?) -> ArtifactLink? {
    guard url.scheme?.lowercased() == "https",
      let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
      let host = components.host, !host.isEmpty,
      components.percentEncodedUser == nil, components.percentEncodedPassword == nil
    else { return nil }
    let parts = url.path.split(separator: "/").map(String.init)
    let fragment = components.percentEncodedFragment.flatMap { $0.isEmpty ? nil : $0 }
    let linked = CommentLink.inFragment(fragment)
    let section = linked == nil ? fragment : nil
    if parts.count >= 2, parts[0] == "p", isToken(parts[1]) {
      return readerLink(
        share: parts[1], rest: Array(parts.dropFirst(2)), section: section, comment: linked,
        reviewed: queryVersion(components))
    }
    guard let origin, RedirectGuard.sameOrigin(url, origin) else { return nil }
    if parts.count == 2, parts[0] == "a", isWords(parts[1]) {
      return ArtifactLink(ref: .words(parts[1].lowercased()), fragment: section, comment: linked)
    }
    let query = components.queryItems ?? []
    func value(_ name: String) -> String? { query.first { $0.name == name }?.value }
    let page = value("page").flatMap { isToken($0) ? $0 : nil }
    let version = versionNumber(value(page == nil ? "version" : "page_version"))
    let comment = linked ?? (value("comments") == "1" ? .list : nil)
    if parts.count == 2, parts[0] == "artifacts", parts[1] == "open", let share = value("share"), isToken(share) {
      return ArtifactLink(
        ref: .share(share), pageID: page, fragment: section, version: version, comment: comment)
    }
    if parts.count == 2, parts[0] == "artifacts", !notIDs.contains(parts[1]), isToken(parts[1]) {
      return ArtifactLink(ref: .id(parts[1]), pageID: page, fragment: section, version: version, comment: comment)
    }
    return nil
  }

  private static func queryVersion(_ components: URLComponents) -> Int? {
    versionNumber(components.queryItems?.first { $0.name == "v" }?.value)
  }

  private static func readerLink(
    share: String, rest: [String], section: String?, comment: CommentLink?, reviewed: Int?
  ) -> ArtifactLink? {
    var rest = rest
    var page: String?
    if rest.count >= 2, rest[0] == "pages", isToken(rest[1]) {
      page = rest[1]
      rest.removeFirst(2)
    }
    var version: Int?
    if rest.count >= 2, rest[0] == "v" {
      guard let number = versionNumber(rest[1]) else { return nil }
      version = number
      rest.removeFirst(2)
    }
    if rest == ["review"] {
      return ArtifactLink(
        ref: .share(share), pageID: page, version: version ?? (page == nil ? reviewed : nil), comment: comment ?? .list)
    }
    guard rest.isEmpty else { return nil }
    return ArtifactLink(ref: .share(share), pageID: page, fragment: section, version: version, comment: comment)
  }

  private static func versionNumber(_ raw: String?) -> Int? {
    guard let raw, raw.count <= 9, raw.allSatisfy(\.isASCII), let number = Int(raw), number > 0 else { return nil }
    return number
  }

  static func isToken(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 128
      && value.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" || $0 == "_" }
  }

  private static func isWords(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 64
      && value.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" }
  }
}

enum LinkOutcome {
  case route(ArtifactRoute)
  case signIn
  case refused
  case unreachable(String)
}

enum ArtifactLinkResolver {
  static func outcome(
    for link: ArtifactLink, api: AgnesAPI, resolve: (ArtifactLink, AgnesAPI) async throws -> ArtifactRoute
  ) async -> LinkOutcome {
    do {
      return .route(try await resolve(link, api))
    } catch APIError.unauthorized {
      return .signIn
    } catch let error as APIError {
      switch error {
      case .transport, .rateLimited, .invalidResponse: return .unreachable(error.userMessage)
      case .server(let status, _, _) where status >= 500 || status == 408 || status == 429:
        return .unreachable(error.userMessage)
      default: return .refused
      }
    } catch {
      return .unreachable(APIError.transport(error.localizedDescription).userMessage)
    }
  }

  static func route(for link: ArtifactLink, api: AgnesAPI) async throws -> ArtifactRoute {
    let id: String
    switch link.ref {
    case .id(let value): id = value
    case .share(let share): id = try await api.artifactByShare(share).id
    case .words(let words): id = try await api.artifactByWords(words).id
    }
    let info = try await api.artifact(id: id)
    var link = link
    if let ref = link.pageID {
      let listed = try await api.artifactPages(id: info.id).map(\.id)
      link = try link.landing(
        on: try await LinkedPage.resolve(ref, listed: listed) {
          try await api.linkedPage(artifactID: info.id, ref: ref)
        })
    }
    if let version = link.version {
      let pageID = link.pageID
      let check = {
        if let pageID {
          let versions = try await api.artifactPageVersions(id: info.id, pageID: pageID)
          guard versions.contains(version) else {
            throw APIError.server(status: 404, code: "version_not_found", message: nil)
          }
        } else {
          try await api.requireArtifactVersion(id: info.id, number: version)
        }
      }
      if link.comment != nil {
        link.version = try await liveVersion(version, check: check)
      } else {
        try await check()
      }
    }
    var homeIsIndex = false
    if link.pageID == nil, link.version == nil {
      homeIsIndex = try await api.spaceHomeIsIndex(id: info.id)
    }
    return route(for: link, info: info, homeIsIndex: homeIsIndex)
  }

  static func liveVersion(_ version: Int, check: () async throws -> Void) async throws -> Int? {
    do {
      try await check()
      return version
    } catch APIError.invalidResponse {
      return nil
    } catch APIError.server(404, _, _) {
      return nil
    }
  }

  static func route(for link: ArtifactLink, info: ArtifactInfo, homeIsIndex: Bool) -> ArtifactRoute {
    ArtifactRoute(
      id: info.id, title: info.title, pageID: link.pageID, fragment: link.fragment, version: link.version,
      spaceIndex: homeIsIndex && link.pageID == nil && link.version == nil, comment: link.comment)
  }
}

enum ReaderOrigin {
  static func parse(_ raw: String?) -> URL? {
    guard let raw, case .success(let origin) = InstanceOrigin.parse(raw), origin.canonical.hasPrefix("https://")
    else { return nil }
    return URL(string: origin.canonical)
  }
}

enum LinkMatch: Equatable {
  case match(String)
  case none
  case ambiguous([String])

  init(_ origins: [String]) {
    switch origins.count {
    case 0: self = .none
    case 1: self = .match(origins[0])
    default: self = .ambiguous(origins)
    }
  }
}

enum LinkAccounts {
  static func origin(
    for url: URL, accounts: [String], readerOrigins: [String: URL] = [:], readerHosts: [String: Set<String>] = [:]
  ) -> String? {
    guard
      case .match(let origin) = match(
        for: url, accounts: accounts, readerOrigins: readerOrigins, readerHosts: readerHosts)
    else { return nil }
    return origin
  }

  static func match(
    for url: URL, accounts: [String], readerOrigins: [String: URL] = [:], readerHosts: [String: Set<String>] = [:]
  ) -> LinkMatch {
    guard url.scheme?.lowercased() == "https", let host = url.host?.lowercased(), !host.isEmpty else { return .none }
    if let match = accounts.first(where: { origin in
      URL(string: origin).map { RedirectGuard.sameOrigin(url, $0) } == true
    }) {
      return .match(match)
    }
    let parts = url.path.split(separator: "/")
    guard parts.count >= 2, parts[0] == "p" else { return .none }
    let declared = accounts.filter { readerOrigins[$0].map { RedirectGuard.sameOrigin(url, $0) } == true }
    if !declared.isEmpty { return LinkMatch(declared) }
    return LinkMatch(accounts.filter { readerHosts[$0]?.contains(host) == true })
  }
}

@MainActor
@Observable
final class ArtifactLinkOpener {
  private(set) var resolving = false
  @ObservationIgnored private var task: Task<Void, Never>?
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private let resolve: (ArtifactLink, AgnesAPI) async throws -> ArtifactRoute

  init(
    resolve: @escaping (ArtifactLink, AgnesAPI) async throws -> ArtifactRoute = {
      try await ArtifactLinkResolver.route(for: $0, api: $1)
    }
  ) {
    self.resolve = resolve
  }

  func open(
    _ url: URL, app: AppModel, push: @escaping (ArtifactRoute) -> Void,
    openOutside: @escaping @MainActor (URL) -> Void = { HandOffs.shared.open($0) }
  ) {
    task?.cancel()
    generation += 1
    guard let (link, target) = app.linkTarget(for: url), let api = AppModel.api(for: target) else {
      resolving = false
      openOutside(url)
      return
    }
    if let route = app.offline.route(for: link, origin: target.origin) {
      resolving = false
      if target.origin == app.session?.origin { push(route) } else { app.showArtifact(route, in: target) }
      return
    }
    let current = generation
    let revision = app.loginRevision
    resolving = true
    task = Task { @MainActor [weak self, resolve] in
      let outcome = await ArtifactLinkResolver.outcome(for: link, api: api, resolve: resolve)
      if case .signIn = outcome { app.expire(rejecting: api) }
      guard let self, !Task.isCancelled, self.generation == current,
        app.loginRevision == revision, app.session != nil, app.isCurrent(target)
      else { return }
      self.resolving = false
      self.task = nil
      switch outcome {
      case .route(let route) where target.origin == app.session?.origin:
        push(route)
      case .route(let route):
        app.showArtifact(route, in: target)
      case .signIn:
        return
      case .refused, .unreachable:
        openOutside(url)
      }
    }
  }

  func cancel() {
    task?.cancel()
    task = nil
    generation += 1
    resolving = false
  }
}

private struct PushArtifactKey: EnvironmentKey {
  static let defaultValue: ((ArtifactRoute) -> Void)? = nil
}

extension EnvironmentValues {
  var pushArtifact: ((ArtifactRoute) -> Void)? {
    get { self[PushArtifactKey.self] }
    set { self[PushArtifactKey.self] = newValue }
  }
}

struct ResolvingBadge: View {
  var body: some View {
    ProgressView()
      .padding(10)
      .background(Capsule().fill(Paper.surface))
      .overlay(Capsule().stroke(Paper.border))
      .padding(.top, 8)
      .accessibilityLabel(PhoneText.openingArtifact)
  }
}

private struct ArtifactLinkHandling: ViewModifier {
  @Environment(AppModel.self) private var app
  @Environment(\.pushArtifact) private var push
  @State private var opener = ArtifactLinkOpener()

  func body(content: Content) -> some View {
    content
      .environment(
        \.openURL,
        OpenURLAction { url in
          guard let push, app.linkTarget(for: url) != nil else {
            HandOffs.shared.note(url)
            return .systemAction
          }
          opener.open(url, app: app, push: push)
          return .handled
        }
      )
      .overlay(alignment: .top) {
        if opener.resolving { ResolvingBadge() }
      }
      .onDisappear { opener.cancel() }
  }
}

extension View {
  func opensArtifactLinksInApp() -> some View {
    modifier(ArtifactLinkHandling())
  }
}
