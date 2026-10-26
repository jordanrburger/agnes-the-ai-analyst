import AuthenticationServices
import UIKit

@MainActor
final class WebSignIn: NSObject, ASWebAuthenticationPresentationContextProviding {
  enum Failure: Error {
    case cancelled
    case failed(String)
  }

  private var session: ASWebAuthenticationSession?

  func run(url: URL, callbackScheme: String) async throws -> URL {
    try await withCheckedThrowingContinuation { continuation in
      let completion: ASWebAuthenticationSession.CompletionHandler = { [weak self] callback, error in
        self?.session = nil
        if let callback {
          continuation.resume(returning: callback)
        } else if let error = error as? ASWebAuthenticationSessionError, error.code == .canceledLogin {
          continuation.resume(throwing: Failure.cancelled)
        } else {
          continuation.resume(throwing: Failure.failed(error?.localizedDescription ?? "no callback"))
        }
      }
      let session: ASWebAuthenticationSession
      if #available(iOS 17.4, *) {
        session = ASWebAuthenticationSession(
          url: url, callback: .customScheme(callbackScheme), completionHandler: completion)
      } else {
        session = ASWebAuthenticationSession(
          url: url, callbackURLScheme: callbackScheme, completionHandler: completion)
      }
      session.prefersEphemeralWebBrowserSession = false
      session.presentationContextProvider = self
      self.session = session
      if !session.start() {
        self.session = nil
        continuation.resume(throwing: Failure.failed("the sign-in window did not open"))
      }
    }
  }

  nonisolated func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
    MainActor.assumeIsolated {
      let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
      if let window = scenes.flatMap(\.windows).first(where: \.isKeyWindow) { return window }
      if let scene = scenes.first { return UIWindow(windowScene: scene) }
      return ASPresentationAnchor()
    }
  }
}
