import AgnesCore
import Foundation
import Observation
import SwiftUI
import UIKit

struct AgentRoute: Hashable, Sendable {
  let slug: String
  let name: String
  var threadID: String? = nil
  var nonce: Int = 0
}

enum MainTab: Hashable {
  case needsYou
  case agents
  case artifacts
  case apps
  case more
}

@MainActor
@Observable
final class AppModel {
  enum Phase: Equatable {
    case locked
    case signedOut(notice: String?)
    case signedIn(AuthSession)
  }

  private static let lastInstanceKey = "lastInstance"

  private(set) var phase: Phase
  private(set) var signingIn = false
  private(set) var signInError: String?
  private(set) var notice: String?
  private(set) var visibleSessionID: String?
  private(set) var restored = false
  private(set) var loginRevision = 0
  private(set) var needsYou = NeedsYouModel()
  private(set) var needsYouListShowing = false
  var sceneActive = false
  var path = NavigationPath()
  var tab: MainTab = .needsYou
  var typedInstance: String

  let push: PushRegistrar
  let reconciler: NotificationReconciler

  typealias Teardown = @Sendable (AuthSession, PushBinding?) async -> Bool

  @ObservationIgnored private let webSignIn = WebSignIn()
  @ObservationIgnored private let sessions: SessionStoring
  @ObservationIgnored private let teardown: Teardown
  @ObservationIgnored private let openExternal: @MainActor (URL) -> Void
  @ObservationIgnored private let needsYouBackend: (AgnesAPI) -> any NeedsYouBackend
  @ObservationIgnored private var needsYouRefresh: (revision: Int, model: NeedsYouModel, task: Task<Void, Never>)?
  @ObservationIgnored private var needsYouFollowUp: Bool?
  @ObservationIgnored private var needsYouRunSerial = 0
  @ObservationIgnored private(set) var teardownTask: Task<Void, Never>?
  @ObservationIgnored private var pendingTap: PushPayload?
  @ObservationIgnored private var routeSerial = 0

  nonisolated static let teardownTimeout: TimeInterval = 10

  init(
    push: PushRegistrar? = nil, reconciler: NotificationReconciler? = nil, sessions: SessionStoring? = nil,
    teardown: Teardown? = nil, openExternal: (@MainActor (URL) -> Void)? = nil,
    needsYouBackend: ((AgnesAPI) -> any NeedsYouBackend)? = nil
  ) {
    let push = push ?? PushRegistrar.live()
    self.push = push
    self.reconciler = reconciler ?? NotificationReconciler(tray: SystemPushCenter())
    self.sessions = sessions ?? KeychainSessionStore()
    self.teardown = teardown ?? Self.networkTeardown
    self.openExternal = openExternal ?? { UIApplication.shared.open($0) }
    self.needsYouBackend = needsYouBackend ?? { $0 }
    typedInstance = UserDefaults.standard.string(forKey: Self.lastInstanceKey) ?? ""
    phase = .locked
    start(self.sessions.load())
    push.onUnauthorized = { [weak self] revision in self?.expireIfCurrent(revision) }
  }

  private func start(_ loaded: SessionLoad) {
    switch loaded {
    case .unavailable:
      phase = .locked
    case .session(let session) where !Self.isExpired(session):
      phase = .signedIn(session)
      loginRevision += 1
      push.begin(session: session, revision: loginRevision)
    case .session, .none:
      sessions.wipe()
      phase = .signedOut(notice: nil)
      _ = push.endLocally()
    }
  }

  @discardableResult
  func resumeIfLocked() -> Bool {
    guard phase == .locked else { return true }
    start(sessions.load())
    return phase != .locked
  }

  var session: AuthSession? {
    if case .signedIn(let session) = phase { return session }
    return nil
  }

  var api: AgnesAPI? {
    guard let session, let origin = session.originURL else { return nil }
    return AgnesAPI(origin: origin, token: session.token)
  }

  func signIn() async {
    guard !signingIn else { return }
    signInError = nil
    let origin: InstanceOrigin
    switch InstanceInput.origin(from: typedInstance) {
    case .success(let parsed): origin = parsed
    case .failure(.insecure):
      signInError = PhoneText.insecureInstance
      return
    case .failure:
      signInError = PhoneText.invalidInstance
      return
    }
    let attempt = SignInAttempt.start(origin: origin)
    guard let url = attempt.authorizeURL, let originURL = URL(string: origin.canonical) else {
      signInError = PhoneText.invalidInstance
      return
    }
    signingIn = true
    defer { signingIn = false }
    do {
      let callback = try await webSignIn.run(url: url, callbackScheme: SignInCallback.scheme)
      let code: String
      switch SignInCallback.code(from: callback, attempt: attempt) {
      case .success(let value): code = value
      case .failure:
        signInError = PhoneText.signInFailed
        return
      }
      let result = try await AgnesAPI(origin: originURL, token: nil)
        .exchange(code: code, verifier: attempt.pkce.verifier)
      let session = AuthSession(
        origin: origin.canonical, token: result.token, tokenID: result.tokenID,
        email: result.email, expiresAt: result.expiresAt)
      guard sessions.save(session) else {
        signInError = PhoneText.signInFailed
        return
      }
      UserDefaults.standard.set(origin.canonical, forKey: Self.lastInstanceKey)
      adopt(session)
      Task { await push.refresh() }
    } catch WebSignIn.Failure.cancelled {
      return
    } catch let error as APIError {
      signInError = error.userMessage
    } catch {
      signInError = PhoneText.signInFailed
    }
  }

  func adopt(_ session: AuthSession) {
    path = NavigationPath()
    tab = .needsYou
    needsYou = NeedsYouModel()
    phase = .signedIn(session)
    loginRevision += 1
    push.begin(session: session, revision: loginRevision)
  }

  func signOut() async {
    guard let session else { return }
    let binding = invalidatePushRouting()
    sessions.wipe()
    path = NavigationPath()
    phase = .signedOut(notice: nil)
    let revision = loginRevision
    let teardown = teardown
    teardownTask = Task { [weak self] in
      let confirmed = await teardown(session, binding)
      guard !confirmed, let self, self.loginRevision == revision, case .signedOut = self.phase else { return }
      self.phase = .signedOut(notice: PhoneText.signOutNotConfirmed)
    }
  }

  func expireIfCurrent(_ revision: Int) {
    guard revision == loginRevision else { return }
    expire()
  }

  func expire(rejecting api: AgnesAPI) {
    guard let token = api.token, token == session?.token else { return }
    expire()
  }

  private func expire() {
    guard session != nil else { return }
    _ = invalidatePushRouting()
    sessions.wipe()
    path = NavigationPath()
    phase = .signedOut(notice: PhoneText.sessionExpired)
  }

  private func invalidatePushRouting() -> PushBinding? {
    MessageImageCache.shared.reset()
    loginRevision += 1
    pendingTap = nil
    notice = nil
    visibleSessionID = nil
    tab = .needsYou
    needsYou = NeedsYouModel()
    return push.endLocally()
  }

  private static let networkTeardown: Teardown = { session, binding in
    guard let origin = session.originURL else { return false }
    let api = AgnesAPI(origin: origin, token: session.token, timeout: teardownTimeout)
    return await PushTeardown.run(
      deviceID: binding?.id,
      deleteDevice: { try await api.deletePushDevice(id: $0) },
      revoke: { try await api.revokeToken(id: session.tokenID) })
  }

  func open(_ route: AgentRoute) {
    guard session != nil else { return }
    var next = NavigationPath()
    next.append(route)
    path = next
    tab = .agents
  }

  func restore() async {
    resumeIfLocked()
    await push.refresh()
    restored = true
    if let tap = pendingTap {
      pendingTap = nil
      await handleTap(tap)
    }
    await reconcileDelivered()
  }

  func didBecomeActive() async {
    guard restored else { return }
    if phase == .locked {
      guard resumeIfLocked() else { return }
      if let tap = pendingTap {
        pendingTap = nil
        await handleTap(tap)
      }
    }
    await push.refresh()
    await reconcileDelivered()
    await refreshNeedsYou()
  }

  func loadMoreNeedsYou() async {
    guard let api else { return }
    let revision = loginRevision
    await needsYou.loadMore(
      api: needsYouBackend(api), onUnauthorized: { [weak self] in self?.expireIfCurrent(revision) })
  }

  func refreshNeedsYou() async {
    await startNeedsYouRefresh(reload: true)
  }

  func needsYouListShownAgain(afterSheet: Bool) async {
    guard needsYouOnScreen, needsYou.phase == .loaded else { return }
    await startNeedsYouRefresh(reload: afterSheet)
  }

  private func startNeedsYouRefresh(reload: Bool) async {
    let revision = loginRevision
    let model = needsYou
    if let running = needsYouRefresh, running.revision == revision, running.model === model {
      needsYouFollowUp = (needsYouFollowUp ?? false) || reload
      await running.task.value
      return
    }
    needsYouRunSerial += 1
    let serial = needsYouRunSerial
    needsYouFollowUp = nil
    let task = Task {
      var next = reload
      while true {
        await self.runNeedsYouRefresh(revision: revision, model: model, reload: next)
        guard serial == self.needsYouRunSerial, revision == self.loginRevision, model === self.needsYou,
          let followUp = self.needsYouFollowUp
        else { break }
        self.needsYouFollowUp = nil
        next = followUp
      }
      if serial == self.needsYouRunSerial { self.needsYouRefresh = nil }
    }
    needsYouRefresh = (revision, model, task)
    await task.value
  }

  private func runNeedsYouRefresh(revision: Int, model: NeedsYouModel, reload: Bool) async {
    guard let api, revision == loginRevision, model === needsYou else { return }
    let backend = needsYouBackend(api)
    let count =
      reload
      ? await model.reload(api: backend, onUnauthorized: { [weak self] in self?.expireIfCurrent(revision) })
      : await model.refreshCount(api: backend, onUnauthorized: { [weak self] in self?.expireIfCurrent(revision) })
    guard let count, revision == loginRevision, model === needsYou else { return }
    reconciler.tray.setBadge(count)
    guard reload, count > 0, needsYouOnScreen else { return }
    let seen = await model.markSeen(
      api: backend, onUnauthorized: { [weak self] in self?.expireIfCurrent(revision) })
    guard seen, revision == loginRevision, model === needsYou else { return }
    let after = await model.refreshCount(
      api: backend, onUnauthorized: { [weak self] in self?.expireIfCurrent(revision) })
    guard let after, revision == loginRevision, model === needsYou else { return }
    reconciler.tray.setBadge(after)
  }

  var needsYouOnScreen: Bool {
    session != nil && sceneActive && tab == .needsYou && needsYouListShowing && !push.explainerVisible
  }

  func setNeedsYouListShowing(_ showing: Bool) {
    needsYouListShowing = showing
  }

  func retract(_ payload: RetractPayload) async {
    await reconciler.retract(payload, settled: settledCheck())
  }

  private func reconcileDelivered() async {
    guard session != nil else { return }
    await reconciler.reconcile(settled: settledCheck())
  }

  private func settledCheck() -> NotificationReconciler.SettledCheck {
    guard let api else { return { _ in false } }
    return { sessionID in
      do {
        return try await api.turnState(sessionID: sessionID) == "idle"
      } catch APIError.server(404, _, _) {
        return true
      } catch {
        return false
      }
    }
  }

  func setSessionVisible(_ sessionID: String, _ visible: Bool) {
    if visible {
      visibleSessionID = sessionID
    } else if visibleSessionID == sessionID {
      visibleSessionID = nil
    }
  }

  func showsBanner(for payload: PushPayload) -> Bool {
    guard let session, push.accepts(payload, session: session) else { return false }
    return payload.sessionID != visibleSessionID
  }

  func handleTap(_ payload: PushPayload) async {
    guard restored, resumeIfLocked() else {
      pendingTap = payload
      return
    }
    guard let session, push.accepts(payload, session: session) else { return }
    await openConversation(sessionID: payload.sessionID)
  }

  func openConversation(sessionID: String, webURL: URL? = nil) async {
    guard let api else { return }
    let revision = loginRevision
    do {
      let rows: [AgentConversationRow]
      do {
        rows = try await api.agentConversations()
      } catch let apiError as APIError where PushRouting.lookupUnavailable(apiError) {
        rows = []
      }
      guard revision == loginRevision else { return }
      routeSerial += 1
      if let route = PushRouting.route(for: sessionID, in: rows, nonce: routeSerial) {
        notice = nil
        open(route)
        return
      }
      _ = try await api.turnState(sessionID: sessionID)
      guard revision == loginRevision else { return }
      if let url = webURL ?? PushRouting.webChatURL(sessionID: sessionID, origin: api.origin) {
        notice = nil
        openExternal(url)
      } else {
        say(PhoneText.notificationUnavailable)
      }
    } catch APIError.server(let status, _, _) where status == 403 || status == 404 {
      guard revision == loginRevision else { return }
      say(PhoneText.notificationUnavailable)
    } catch APIError.unauthorized {
      guard revision == loginRevision else { return }
      expire()
    } catch let apiError as APIError {
      guard revision == loginRevision else { return }
      say(apiError.userMessage)
    } catch {
      return
    }
  }

  func dismissNotice() {
    notice = nil
  }

  private func say(_ text: String) {
    notice = text
    Task {
      try? await Task.sleep(nanoseconds: 6_000_000_000)
      if notice == text { notice = nil }
    }
  }

  static func isExpired(_ session: AuthSession, now: Date = Date()) -> Bool {
    guard let raw = session.expiresAt else { return false }
    let normalized = raw.replacingOccurrences(of: " ", with: "T")
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let plain = ISO8601DateFormatter()
    guard let date = formatter.date(from: normalized) ?? plain.date(from: normalized) else { return false }
    return date <= now
  }
}
