import AgnesCore
import CryptoKit
import Foundation
import Security

struct PKCE: Equatable, Sendable {
  let verifier: String
  let challenge: String

  static func make() -> PKCE {
    let verifier = randomToken(byteCount: 32)
    return PKCE(verifier: verifier, challenge: challenge(for: verifier))
  }

  static func challenge(for verifier: String) -> String {
    base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))
  }

  static func randomToken(byteCount: Int) -> String {
    var bytes = [UInt8](repeating: 0, count: byteCount)
    if SecRandomCopyBytes(kSecRandomDefault, byteCount, &bytes) != errSecSuccess {
      var generator = SystemRandomNumberGenerator()
      bytes = (0..<byteCount).map { _ in UInt8.random(in: .min ... .max, using: &generator) }
    }
    return base64URL(Data(bytes))
  }

  static func base64URL(_ data: Data) -> String {
    data.base64EncodedString()
      .replacingOccurrences(of: "+", with: "-")
      .replacingOccurrences(of: "/", with: "_")
      .replacingOccurrences(of: "=", with: "")
  }
}

struct SignInAttempt: Equatable, Sendable {
  let origin: InstanceOrigin
  let state: String
  let pkce: PKCE

  static func start(origin: InstanceOrigin) -> SignInAttempt {
    SignInAttempt(origin: origin, state: PKCE.randomToken(byteCount: 32), pkce: .make())
  }

  var authorizeURL: URL? {
    guard var components = URLComponents(string: origin.canonical + "/cli/auth/start") else {
      return nil
    }
    components.queryItems = [
      URLQueryItem(name: "redirect", value: "ios"),
      URLQueryItem(name: "state", value: state),
      URLQueryItem(name: "code_challenge", value: pkce.challenge),
      URLQueryItem(name: "code_challenge_method", value: "S256"),
    ]
    return components.url
  }
}

enum InstanceInput {
  enum Failure: Error, Equatable {
    case invalid
    case insecure
  }

  static func origin(from typed: String) -> Result<InstanceOrigin, Failure> {
    switch InstanceOrigin.parseTyped(typed) {
    case .success(let origin):
      return origin.canonical.hasPrefix("https://") ? .success(origin) : .failure(.insecure)
    case .failure(.insecureScheme):
      return .failure(.insecure)
    case .failure:
      return .failure(.invalid)
    }
  }
}

enum SignInCallback {
  static let scheme = "com.keboola.agnes.ios"
  static let path = "/auth/callback"

  enum Failure: Error, Equatable {
    case notACallback
    case missing(String)
    case duplicate(String)
    case stateMismatch
    case issuerMismatch
  }

  static func code(from url: URL, attempt: SignInAttempt) -> Result<String, Failure> {
    guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
      components.scheme?.lowercased() == scheme,
      components.host == nil || components.host == "",
      components.percentEncodedUser == nil, components.port == nil,
      components.path == path,
      components.fragment == nil
    else { return .failure(.notACallback) }
    let items = components.queryItems ?? []
    var values: [String: String] = [:]
    for name in ["code", "state", "iss"] {
      let matches = items.filter { $0.name == name }
      if matches.count > 1 { return .failure(.duplicate(name)) }
      guard let value = matches.first?.value, !value.isEmpty else { return .failure(.missing(name)) }
      values[name] = value
    }
    guard values["state"] == attempt.state else { return .failure(.stateMismatch) }
    guard case .success(let issuer) = InstanceOrigin.parse(values["iss"] ?? ""),
      issuer.canonical == attempt.origin.canonical
    else { return .failure(.issuerMismatch) }
    return .success(values["code"] ?? "")
  }
}
