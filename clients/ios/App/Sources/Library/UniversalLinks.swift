import Foundation
import Observation
import SwiftUI
import UIKit

enum BrowserLink {
  static let queryKeys: Set<String> = [
    "reader", "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "c", "latest", "next", "raw",
    "refresh", "representation", "t",
  ]

  static func wantsBrowser(_ url: URL) -> Bool {
    items(url).contains { queryKeys.contains($0.name) && $0.value?.isEmpty == false }
  }

  static func marked(_ url: URL) -> URL {
    let parts = url.path.split(separator: "/")
    guard parts.count >= 2, parts[0] == "p",
      var components = URLComponents(url: url, resolvingAgainstBaseURL: false)
    else { return url }
    let kept = (components.percentEncodedQueryItems ?? []).filter { $0.name != "reader" }
    components.percentEncodedQueryItems = kept + [URLQueryItem(name: "reader", value: "once")]
    return components.url ?? url
  }

  private static func items(_ url: URL) -> [URLQueryItem] {
    URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
  }
}

enum LinkQuestion: Equatable {
  case leave(title: String)
  case choose([String])
  case noAccount(offersSignIn: Bool)
  case signInAgain(origin: String, offersSignIn: Bool)
  case unreachable(String)
}

enum LinkAnswer: Equatable {
  case open
  case browser
  case signIn
  case tryAgain
  case account(String)
  case cancel
}

@MainActor
protocol LinkSurface: AnyObject {
  var covered: Bool { get }
  var asking: Bool { get }
  func ask(_ question: LinkQuestion, answer: @escaping @MainActor (LinkAnswer) -> Void)
  func withdraw()
  func uncover()
  func browse(_ url: URL)
}

@MainActor
final class ReaderHandle {
  var artifactID = ""
  var origin: String?
  var version: () -> Int? = { nil }
  var land: (ArtifactRoute) -> Void = { _ in }
  var close: () -> Void = {}

  func release() {
    version = { nil }
    land = { _ in }
    close = {}
  }
}

struct UniversalLinkHandling: ViewModifier {
  @Environment(AppModel.self) private var app

  func body(content: Content) -> some View {
    content
      .overlay(alignment: .top) {
        if app.links.opening { ResolvingBadge() }
      }
      .onOpenURL { app.links.receive($0) }
      .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
        if let url = activity.webpageURL { app.links.receive(url) }
      }
      .onChange(of: app.push.explainerVisible) { _, _ in app.links.wake() }
  }
}

@MainActor
@Observable
final class UniversalLinks {
  nonisolated static let associatedHosts: Set<String> = [
    "artifacts.agnes.keboola.dev", "artifacts.agnes.keboola.systems",
  ]
  nonisolated static let lifetime: TimeInterval = 600
  nonisolated static let discoveryLimit: TimeInterval = 5

  typealias Resolve = (ArtifactLink, AgnesAPI) async throws -> ArtifactRoute

  private struct Held {
    let url: URL
    let receivedAt: Date
  }

  private(set) var opening = false
  private(set) var question: LinkQuestion?
  private(set) var awaitingSignIn = false
  @ObservationIgnored weak var app: AppModel?
  @ObservationIgnored private let surface: LinkSurface
  @ObservationIgnored private let hosts: Set<String>
  @ObservationIgnored private let resolve: Resolve
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored private var held: Held?
  @ObservationIgnored private var landing: (route: ArtifactRoute, account: Account)?
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var task: Task<Void, Never>?
  @ObservationIgnored private var readers: [ReaderHandle] = []

  init(
    surface: LinkSurface? = nil, hosts: Set<String> = UniversalLinks.associatedHosts,
    resolve: @escaping Resolve = { try await ArtifactLinkResolver.route(for: $0, api: $1) },
    now: @escaping () -> Date = Date.init
  ) {
    self.surface = surface ?? SystemLinkSurface()
    self.hosts = hosts
    self.resolve = resolve
    self.now = now
  }

  var isHolding: Bool { held != nil }

  func receive(_ url: URL) {
    guard accepts(url) else { return }
    if held?.url == url, task != nil || (question != nil && surface.asking) { return }
    drop()
    app?.forgetPendingTap()
    held = Held(url: url, receivedAt: now())
    wake()
  }

  func wake() {
    guard let held else { return }
    guard now().timeIntervalSince(held.receivedAt) < Self.lifetime else { return drop() }
    guard let app, app.phase != .locked, app.sceneActive, !app.signingIn, !app.push.explainerVisible else { return }
    if question != nil, !surface.asking || (asksForAccount && app.linkMatch(for: held.url) != .none) { unask() }
    guard task == nil, question == nil, !awaitingSignIn else { return }
    run(held.url)
  }

  func drop() {
    generation += 1
    task?.cancel()
    task = nil
    opening = false
    if question != nil { unask() }
    held = nil
    landing = nil
    awaitingSignIn = false
  }

  func signedIn() {
    awaitingSignIn = false
  }

  func signInClosed() {
    if awaitingSignIn { drop() }
  }

  func appeared(_ reader: ReaderHandle) {
    readers.removeAll { $0 === reader }
    readers.append(reader)
  }

  func disappeared(_ reader: ReaderHandle) {
    readers.removeAll { $0 === reader }
    reader.release()
  }

  private var asksForAccount: Bool {
    if case .noAccount = question { return true }
    return false
  }

  private func accepts(_ url: URL) -> Bool {
    guard url.scheme?.lowercased() == "https", url.user == nil, url.password == nil, url.port ?? 443 == 443,
      let host = url.host?.lowercased()
    else { return false }
    return hosts.contains(host)
  }

  private func unask() {
    surface.withdraw()
    question = nil
    generation += 1
  }

  private func run(_ url: URL, in chosen: Account? = nil) {
    generation += 1
    let current = generation
    opening = true
    task = Task { [weak self] in
      await self?.work(url, chosen: chosen, current: current)
      guard let self, self.generation == current else { return }
      self.task = nil
      self.opening = false
    }
  }

  private func work(_ url: URL, chosen: Account?, current: Int) async {
    guard let app else { return }
    guard !BrowserLink.wantsBrowser(url), ArtifactLink.classify(url, origin: nil) != nil else { return browse(url) }
    let account: Account
    if let chosen {
      guard app.isCurrent(chosen) else { return ask(noAccount) }
      account = chosen
    } else {
      let match = await match(url, app: app, current: current)
      guard generation == current else { return }
      switch match {
      case .match(let origin):
        guard let found = app.accounts.first(where: { $0.origin == origin }) else { return ask(noAccount) }
        account = found
      case .ambiguous(let origins): return ask(.choose(origins))
      case .none: return ask(noAccount)
      }
    }
    guard let api = AppModel.api(for: account), let link = ArtifactLink.classify(url, origin: account.session.originURL)
    else { return browse(url) }
    if let route = app.offline.route(for: link, origin: account.origin) {
      return land(route, in: account, moved: false)
    }
    let revision = app.loginRevision
    let outcome = await ArtifactLinkResolver.outcome(for: link, api: api, resolve: resolve)
    guard generation == current else { return }
    if case .signIn = outcome {
      app.expire(rejecting: api)
      guard generation == current else { return }
      return ask(.signInAgain(origin: account.origin, offersSignIn: !surface.covered))
    }
    guard app.isCurrent(account) else { return ask(noAccount) }
    switch outcome {
    case .route(let route): land(route, in: account, moved: app.loginRevision != revision)
    case .refused: browse(url)
    case .unreachable(let message): ask(.unreachable(message))
    case .signIn: return
    }
  }

  private func match(_ url: URL, app: AppModel, current: Int) async -> LinkMatch {
    var found = app.linkMatch(for: url)
    guard found == .none else { return found }
    for account in app.accounts { await app.offline.ready(account.origin) }
    guard generation == current else { return .none }
    found = app.linkMatch(for: url)
    guard found == .none, !app.accounts.isEmpty else { return found }
    await app.discoverReaderOrigins(within: Self.discoveryLimit)
    guard generation == current else { return .none }
    return app.linkMatch(for: url)
  }

  private var noAccount: LinkQuestion { .noAccount(offersSignIn: !surface.covered) }

  private func reader(for route: ArtifactRoute, in account: Account) -> ReaderHandle? {
    guard account.origin == app?.session?.origin, let reader = readers.last, reader.origin == account.origin,
      reader.artifactID == route.id, reader.version() == route.version
    else { return nil }
    return reader
  }

  private func land(_ route: ArtifactRoute, in account: Account, moved: Bool) {
    guard let app else { return }
    let switches = account.origin != app.session?.origin
    if surface.covered || moved || (switches && app.switchLosesText) {
      landing = (route, account)
      ask(.leave(title: route.title))
    } else {
      arrive(route, in: account)
    }
  }

  private func arrive(_ route: ArtifactRoute, in account: Account) {
    let reader = reader(for: route, in: account)
    held = nil
    landing = nil
    if let reader {
      reader.land(route)
    } else {
      app?.showLinkedArtifact(route, in: account)
    }
  }

  private func ask(_ next: LinkQuestion) {
    generation += 1
    task = nil
    opening = false
    question = next
    let asked = generation
    surface.ask(next) { [weak self] answer in
      guard let self, self.generation == asked, self.question == next else { return }
      self.question = nil
      self.answered(answer, to: next)
    }
  }

  private func answered(_ answer: LinkAnswer, to asked: LinkQuestion) {
    guard let url = held?.url, let app else { return drop() }
    switch answer {
    case .cancel: drop()
    case .browser: browse(url)
    case .tryAgain: run(url)
    case .account(let origin):
      guard let account = app.accounts.first(where: { $0.origin == origin }) else { return ask(noAccount) }
      run(url, in: account)
    case .signIn:
      awaitingSignIn = true
      if case .signInAgain(let origin, _) = asked {
        app.signInForLink(to: origin)
      } else {
        app.signInForLink(to: nil)
      }
    case .open:
      guard let landing, app.isCurrent(landing.account) else { return ask(noAccount) }
      readers.last?.close()
      app.addingServer = false
      if surface.covered { surface.uncover() }
      arrive(landing.route, in: landing.account)
    }
  }

  private func browse(_ url: URL) {
    drop()
    surface.browse(BrowserLink.marked(url))
  }
}

@MainActor
final class SystemLinkSurface: LinkSurface {
  private var alert: UIAlertController?
  private var presenting: Task<Void, Never>?

  var covered: Bool {
    presented.contains { $0 !== alert && !$0.isBeingDismissed }
  }

  var asking: Bool {
    presenting != nil || alert?.presentingViewController != nil
  }

  func ask(_ question: LinkQuestion, answer: @escaping @MainActor (LinkAnswer) -> Void) {
    withdraw()
    let alert = Self.alert(for: question) { [weak self] chosen in
      self?.alert = nil
      answer(chosen)
    }
    self.alert = alert
    presenting = Task { [weak self] in
      for _ in 0..<50 {
        guard !Task.isCancelled, let self else { return }
        if let top = self.top {
          top.present(alert, animated: true)
          self.presenting = nil
          return
        }
        try? await Task.sleep(for: .milliseconds(100))
      }
      guard !Task.isCancelled, let self else { return }
      self.presenting = nil
      self.alert = nil
      answer(.cancel)
    }
  }

  func withdraw() {
    presenting?.cancel()
    presenting = nil
    alert?.presentingViewController?.dismiss(animated: false)
    alert = nil
  }

  func uncover() {
    root?.dismiss(animated: false)
  }

  func browse(_ url: URL) {
    UIApplication.shared.open(url)
  }

  private var root: UIViewController? {
    UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow?.rootViewController }.first
  }

  private var presented: [UIViewController] {
    Array(sequence(first: root, next: { $0?.presentedViewController }).compactMap { $0 }.dropFirst())
  }

  private var top: UIViewController? {
    guard let top = presented.last ?? root, !presented.contains(where: \.isBeingDismissed), !top.isBeingPresented,
      top.viewIfLoaded?.window != nil
    else { return nil }
    return top
  }

  private static func alert(
    for question: LinkQuestion, answer: @escaping @MainActor (LinkAnswer) -> Void
  ) -> UIAlertController {
    let alert = UIAlertController(
      title: PhoneText.linkTitle(question), message: PhoneText.linkMessage(question), preferredStyle: .alert)
    func add(_ title: String, _ chosen: LinkAnswer, style: UIAlertAction.Style = .default) {
      alert.addAction(UIAlertAction(title: title, style: style) { _ in answer(chosen) })
    }
    switch question {
    case .leave:
      add(PhoneText.open, .open)
      add(PhoneText.openInBrowser, .browser)
      add(PhoneText.notNow, .cancel, style: .cancel)
    case .choose(let origins):
      for origin in origins { add(ServerDisplay.host(origin), .account(origin)) }
      add(PhoneText.openInBrowser, .browser)
      add(PhoneText.cancel, .cancel, style: .cancel)
    case .noAccount(let offersSignIn), .signInAgain(_, let offersSignIn):
      add(PhoneText.openInBrowser, .browser)
      if offersSignIn { add(PhoneText.signInButton, .signIn) }
      add(PhoneText.cancel, .cancel, style: .cancel)
    case .unreachable:
      add(PhoneText.tryAgain, .tryAgain)
      add(PhoneText.openInBrowser, .browser)
      add(PhoneText.cancel, .cancel, style: .cancel)
    }
    return alert
  }
}
