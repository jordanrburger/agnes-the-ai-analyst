import AgnesCore
import Foundation
import Observation
import SwiftUI

struct AgentRoute: Hashable, Sendable {
  let slug: String
  let name: String
}

@MainActor
@Observable
final class AppModel {
  enum Phase: Equatable {
    case signedOut(notice: String?)
    case signedIn(AuthSession)
  }

  private static let lastInstanceKey = "lastInstance"

  private(set) var phase: Phase
  private(set) var signingIn = false
  private(set) var signInError: String?
  private(set) var loginRevision = 0
  var path = NavigationPath()
  var typedInstance: String

  typealias Teardown = @Sendable (AuthSession) async -> Bool

  @ObservationIgnored private let webSignIn = WebSignIn()
  @ObservationIgnored private let sessions: SessionStoring
  @ObservationIgnored private let teardown: Teardown
  @ObservationIgnored private(set) var teardownTask: Task<Void, Never>?

  static let teardownTimeout: TimeInterval = 10

  init(sessions: SessionStoring? = nil, teardown: Teardown? = nil) {
    self.sessions = sessions ?? KeychainSessionStore()
    self.teardown = teardown ?? Self.networkTeardown
    typedInstance = UserDefaults.standard.string(forKey: Self.lastInstanceKey) ?? ""
    if let session = self.sessions.load(), !Self.isExpired(session) {
      phase = .signedIn(session)
      loginRevision = 1
    } else {
      self.sessions.wipe()
      phase = .signedOut(notice: nil)
    }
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
      path = NavigationPath()
      phase = .signedIn(session)
      loginRevision += 1
    } catch WebSignIn.Failure.cancelled {
      return
    } catch let error as APIError {
      signInError = error.userMessage
    } catch {
      signInError = PhoneText.signInFailed
    }
  }

  func signOut() async {
    guard let session else { return }
    loginRevision += 1
    sessions.wipe()
    path = NavigationPath()
    phase = .signedOut(notice: nil)
    let revision = loginRevision
    let teardown = teardown
    teardownTask = Task { [weak self] in
      let confirmed = await teardown(session)
      guard !confirmed, let self, self.loginRevision == revision, case .signedOut = self.phase else { return }
      self.phase = .signedOut(notice: PhoneText.signOutNotConfirmed)
    }
  }

  func expire() {
    guard session != nil else { return }
    loginRevision += 1
    sessions.wipe()
    path = NavigationPath()
    phase = .signedOut(notice: PhoneText.sessionExpired)
  }

  private static let networkTeardown: Teardown = { session in
    guard let origin = session.originURL else { return false }
    let api = AgnesAPI(origin: origin, token: session.token, timeout: teardownTimeout)
    return (try? await api.revokeToken(id: session.tokenID)) != nil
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
