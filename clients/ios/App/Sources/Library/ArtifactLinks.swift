import AgnesCore
import Observation
import SwiftUI
import UIKit

enum ArtifactLinkRef: Equatable, Sendable {
  case id(String)
  case share(String)
  case words(String)
}

struct ArtifactLink: Equatable, Sendable {
  let ref: ArtifactLinkRef
  var pageID: String?
  var fragment: String?

  private static let notIDs: Set<String> = ["handoff", "design-systems", "open"]

  static func classify(_ url: URL, origin: URL?) -> ArtifactLink? {
    guard url.scheme?.lowercased() == "https",
      let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
      let host = components.host, !host.isEmpty,
      components.percentEncodedUser == nil, components.percentEncodedPassword == nil
    else { return nil }
    let parts = url.path.split(separator: "/").map(String.init)
    let fragment = components.percentEncodedFragment.flatMap { $0.isEmpty ? nil : $0 }
    if parts.count >= 2, parts[0] == "p", isToken(parts[1]) {
      return readerLink(share: parts[1], rest: Array(parts.dropFirst(2)), fragment: fragment)
    }
    guard let origin, RedirectGuard.sameOrigin(url, origin) else { return nil }
    if parts.count == 2, parts[0] == "a", isWords(parts[1]) {
      return ArtifactLink(ref: .words(parts[1].lowercased()), fragment: fragment)
    }
    let query = components.queryItems ?? []
    let page = query.first { $0.name == "page" }?.value.flatMap { isToken($0) ? $0 : nil }
    if parts.count == 2, parts[0] == "artifacts", parts[1] == "open",
      let share = query.first(where: { $0.name == "share" })?.value, isToken(share)
    {
      return ArtifactLink(ref: .share(share), pageID: page, fragment: fragment)
    }
    if parts.count == 2, parts[0] == "artifacts", !notIDs.contains(parts[1]), isToken(parts[1]) {
      return ArtifactLink(ref: .id(parts[1]), pageID: page, fragment: fragment)
    }
    return nil
  }

  private static func readerLink(share: String, rest: [String], fragment: String?) -> ArtifactLink? {
    var rest = rest
    var page: String?
    if rest.count >= 2, rest[0] == "pages", isToken(rest[1]) {
      page = rest[1]
      rest.removeFirst(2)
    }
    if rest.count == 2, rest[0] == "v", Int(rest[1]) != nil { rest.removeAll() }
    guard rest.isEmpty else { return nil }
    return ArtifactLink(ref: .share(share), pageID: page, fragment: fragment)
  }

  private static func isToken(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 128
      && value.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" || $0 == "_" }
  }

  private static func isWords(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 64
      && value.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" }
  }
}

enum ArtifactLinkResolver {
  static func route(for link: ArtifactLink, api: AgnesAPI) async throws -> ArtifactRoute {
    let info: ArtifactInfo
    switch link.ref {
    case .id(let id): info = try await api.artifact(id: id)
    case .share(let share): info = try await api.artifactByShare(share)
    case .words(let words): info = try await api.artifactByWords(words)
    }
    if let pageID = link.pageID {
      let pages = try await api.artifactPages(id: info.id)
      guard pages.contains(where: { $0.id == pageID }) else { throw APIError.invalidResponse }
    }
    return ArtifactRoute(id: info.id, title: info.title, pageID: link.pageID, fragment: link.fragment)
  }
}

@MainActor
@Observable
final class ArtifactLinkOpener {
  private(set) var resolving = false
  @ObservationIgnored private var task: Task<Void, Never>?
  @ObservationIgnored private var generation = 0

  func open(_ link: ArtifactLink, url: URL, app: AppModel, push: @escaping (ArtifactRoute) -> Void) {
    task?.cancel()
    generation += 1
    guard let api = app.api else {
      resolving = false
      UIApplication.shared.open(url)
      return
    }
    let current = generation
    let revision = app.loginRevision
    resolving = true
    task = Task { @MainActor [weak self] in
      let outcome: Result<ArtifactRoute, Error>
      do {
        outcome = .success(try await ArtifactLinkResolver.route(for: link, api: api))
      } catch {
        outcome = .failure(error)
      }
      guard let self, !Task.isCancelled, self.generation == current,
        app.loginRevision == revision, app.session != nil
      else { return }
      self.resolving = false
      self.task = nil
      switch outcome {
      case .success(let route):
        push(route)
      case .failure(APIError.unauthorized):
        app.expire()
      case .failure:
        UIApplication.shared.open(url, options: [:], completionHandler: nil)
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
          guard let push, let link = ArtifactLink.classify(url, origin: app.api?.origin) else {
            return .systemAction
          }
          opener.open(link, url: url, app: app, push: push)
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
