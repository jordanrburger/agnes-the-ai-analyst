import AgnesCore
import Foundation
import Observation

struct AgentRoute: Hashable, Sendable {
  let slug: String
  let name: String
  let threadID: String?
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
  var path: [AgentRoute] = []
  var typedInstance: String

  @ObservationIgnored private let webSignIn = WebSignIn()

  init() {
    typedInstance = UserDefaults.standard.string(forKey: Self.lastInstanceKey) ?? ""
    if let session = SessionKeychain.load(), !Self.isExpired(session) {
      phase = .signedIn(session)
    } else {
      SessionKeychain.wipe()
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
      guard SessionKeychain.save(session) else {
        signInError = PhoneText.signInFailed
        return
      }
      UserDefaults.standard.set(origin.canonical, forKey: Self.lastInstanceKey)
      path = []
      phase = .signedIn(session)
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
    var confirmed = false
    if let api {
      confirmed = (try? await api.revokeToken(id: session.tokenID)) != nil
    }
    SessionKeychain.wipe()
    path = []
    phase = .signedOut(notice: confirmed ? nil : PhoneText.signOutNotConfirmed)
  }

  func expire() {
    guard session != nil else { return }
    SessionKeychain.wipe()
    path = []
    phase = .signedOut(notice: PhoneText.sessionExpired)
  }

  func open(_ route: AgentRoute) {
    guard session != nil else { return }
    path = [route]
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
