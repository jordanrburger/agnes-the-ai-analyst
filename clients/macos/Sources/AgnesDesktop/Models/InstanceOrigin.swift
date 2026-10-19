import Foundation

public struct InstanceOrigin: Equatable, Hashable, Sendable {
  public enum Failure: Error, Equatable, Sendable {
    case empty
    case malformed
    case unsupportedScheme
    case insecureScheme
    case hasCredentials
    case hasPathQueryOrFragment
    case invalidHost
  }

  public let canonical: String

  public static let loopbackHosts: Set<String> = ["localhost", "127.0.0.1", "::1"]

  private static let hostPattern = #"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$"#

  public static func parse(_ text: String) -> Result<InstanceOrigin, Failure> {
    guard !text.isEmpty else { return .failure(.empty) }
    let forbidden = CharacterSet.whitespacesAndNewlines.union(.controlCharacters)
    guard !text.unicodeScalars.contains(where: { forbidden.contains($0) }) else {
      return .failure(.malformed)
    }
    guard let components = URLComponents(string: text), let scheme = components.scheme?.lowercased()
    else { return .failure(.malformed) }
    guard scheme == "https" || scheme == "http" else { return .failure(.unsupportedScheme) }
    guard components.percentEncodedUser == nil, components.percentEncodedPassword == nil else {
      return .failure(.hasCredentials)
    }
    guard components.percentEncodedQuery == nil, components.percentEncodedFragment == nil,
      components.percentEncodedPath.isEmpty || components.percentEncodedPath == "/"
    else { return .failure(.hasPathQueryOrFragment) }
    guard let rawHost = components.host?.lowercased(), !rawHost.isEmpty else {
      return .failure(.invalidHost)
    }
    let host = rawHost.hasPrefix("[") && rawHost.hasSuffix("]") ? String(rawHost.dropFirst().dropLast()) : rawHost
    let isLoopback = loopbackHosts.contains(host)
    guard isLoopback || host.range(of: hostPattern, options: .regularExpression) != nil else {
      return .failure(.invalidHost)
    }
    if scheme == "http", !isLoopback { return .failure(.insecureScheme) }
    let defaultPort = scheme == "https" ? 443 : 80
    var canonical = "\(scheme)://\(host.contains(":") ? "[\(host)]" : host)"
    if let port = components.port, port != defaultPort { canonical += ":\(port)" }
    return .success(InstanceOrigin(canonical: canonical))
  }

  public static func parseTyped(_ raw: String) -> Result<InstanceOrigin, Failure> {
    let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !text.isEmpty else { return .failure(.empty) }
    return parse(text.contains("://") ? text : "https://" + text)
  }
}

public enum ConnectLink {
  public enum Failure: Error, Equatable, Sendable {
    case notAConnectLink
    case origin(InstanceOrigin.Failure)
  }

  public static func parse(_ url: URL) -> Result<InstanceOrigin, Failure> {
    guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
      components.scheme?.lowercased() == "agnes",
      components.host?.lowercased() == "connect",
      components.percentEncodedUser == nil, components.percentEncodedPassword == nil,
      components.port == nil, components.percentEncodedPath.isEmpty,
      components.percentEncodedFragment == nil,
      let items = components.queryItems, items.count == 1,
      items[0].name == "server", let value = items[0].value
    else { return .failure(.notAConnectLink) }
    switch InstanceOrigin.parse(value) {
    case .success(let origin): return .success(origin)
    case .failure(let failure): return .failure(.origin(failure))
    }
  }
}
