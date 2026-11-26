import Foundation

public enum RemoteArtifactLinkRef: Equatable, Hashable, Sendable {
  case id(String)
  case share(String)
  case words(String)
}

public enum ArtifactCommentLink: Equatable, Hashable, Sendable {
  case list
  case thread(String)
  case reply(String)

  static func inFragment(_ fragment: String?) -> ArtifactCommentLink? {
    guard let fragment else { return nil }
    for (prefix, make) in [("rv-thread-", ArtifactCommentLink.thread), ("rv-reply-", ArtifactCommentLink.reply)]
    where fragment.hasPrefix(prefix) {
      let id = String(fragment.dropFirst(prefix.count))
      return RemoteArtifactLink.isToken(id) ? make(id) : nil
    }
    return nil
  }
}

public struct RemoteArtifactLink: Equatable, Hashable, Sendable {
  public let ref: RemoteArtifactLinkRef
  public var pageID: String?
  public var fragment: String?
  public var version: Int?
  public var comment: ArtifactCommentLink?

  public init(
    ref: RemoteArtifactLinkRef, pageID: String? = nil, fragment: String? = nil, version: Int? = nil,
    comment: ArtifactCommentLink? = nil
  ) {
    self.ref = ref
    self.pageID = pageID
    self.fragment = fragment
    self.version = version
    self.comment = comment
  }

  private static let notIDs: Set<String> = ["handoff", "design-systems", "open"]

  public static func classify(_ url: URL, origin: URL?) -> RemoteArtifactLink? {
    guard url.scheme?.lowercased() == "https",
      let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
      let host = components.host, !host.isEmpty,
      components.percentEncodedUser == nil, components.percentEncodedPassword == nil
    else { return nil }
    let parts = url.path.split(separator: "/").map(String.init)
    let fragment = components.percentEncodedFragment.flatMap { $0.isEmpty ? nil : $0 }
    let linked = ArtifactCommentLink.inFragment(fragment)
    let section = linked == nil ? fragment : nil
    if parts.count >= 2, parts[0] == "p", isToken(parts[1]) {
      return readerLink(
        share: parts[1], rest: Array(parts.dropFirst(2)), section: section, comment: linked,
        reviewed: versionNumber(components.queryItems?.first { $0.name == "v" }?.value))
    }
    guard let origin, AgnesRedirectGuard.sameOrigin(url, origin) else { return nil }
    if parts.count == 2, parts[0] == "a", isWords(parts[1]) {
      return RemoteArtifactLink(ref: .words(parts[1].lowercased()), fragment: section, comment: linked)
    }
    let query = components.queryItems ?? []
    func value(_ name: String) -> String? { query.first { $0.name == name }?.value }
    let page = value("page").flatMap { isToken($0) ? $0 : nil }
    let version = versionNumber(value(page == nil ? "version" : "page_version"))
    let comment = linked ?? (value("comments") == "1" ? .list : nil)
    if parts.count == 2, parts[0] == "artifacts", parts[1] == "open", let share = value("share"), isToken(share) {
      return RemoteArtifactLink(ref: .share(share), pageID: page, fragment: section, version: version, comment: comment)
    }
    if parts.count == 2, parts[0] == "artifacts", !notIDs.contains(parts[1]), isToken(parts[1]) {
      return RemoteArtifactLink(ref: .id(parts[1]), pageID: page, fragment: section, version: version, comment: comment)
    }
    return nil
  }

  private static func readerLink(
    share: String, rest: [String], section: String?, comment: ArtifactCommentLink?, reviewed: Int?
  ) -> RemoteArtifactLink? {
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
      return RemoteArtifactLink(
        ref: .share(share), pageID: page, version: version ?? (page == nil ? reviewed : nil),
        comment: comment ?? .list)
    }
    guard rest.isEmpty else { return nil }
    return RemoteArtifactLink(ref: .share(share), pageID: page, fragment: section, version: version, comment: comment)
  }

  static func versionNumber(_ raw: String?) -> Int? {
    guard let raw, raw.count <= 9, raw.allSatisfy(\.isASCII), let number = Int(raw), number > 0 else { return nil }
    return number
  }

  public static func isToken(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 128
      && value.unicodeScalars.allSatisfy {
        CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" || $0 == "_"
      }
  }

  private static func isWords(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 64
      && value.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) && $0.isASCII || $0 == "-" }
  }
}

public enum RemoteArtifactReading {
  public static func embedURL(
    readerURL: String, version: Int, pageID: String?, code: RemoteEmbedCode, fragment: String? = nil
  ) -> URL? {
    guard version > 0, !code.code.isEmpty,
      var components = URLComponents(string: readerURL),
      components.scheme?.lowercased() == "https",
      let host = components.host, !host.isEmpty,
      components.percentEncodedUser == nil, components.percentEncodedPassword == nil
    else { return nil }
    var base = components.percentEncodedPath
    while base.hasSuffix("/") { base.removeLast() }
    if let pageID {
      guard !pageID.isEmpty else { return nil }
      base += "/pages/\(AgnesRESTClient.segment(pageID))"
    }
    components.percentEncodedPath = "\(base)/v/\(version)/embed"
    var unreserved = CharacterSet.alphanumerics
    unreserved.insert(charactersIn: "-._~")
    guard let encoded = code.code.addingPercentEncoding(withAllowedCharacters: unreserved) else { return nil }
    var items = [URLQueryItem(name: "c", value: encoded)]
    if code.purpose == .view { items.append(URLQueryItem(name: "view", value: "1")) }
    components.percentEncodedQueryItems = items
    components.fragment = nil
    guard let url = components.url else { return nil }
    guard let fragment, !fragment.isEmpty, !fragment.contains("#") else { return url }
    return URL(string: url.absoluteString + "#" + fragment) ?? url
  }

  public static func pinned(_ readerURL: URL, version: Int?) -> URL {
    guard let version, version > 0,
      var components = URLComponents(url: readerURL, resolvingAgainstBaseURL: false)
    else { return readerURL }
    var path = components.percentEncodedPath
    while path.hasSuffix("/") { path.removeLast() }
    components.percentEncodedPath = "\(path)/v/\(version)"
    return components.url ?? readerURL
  }

  public static func readerHost(_ readerURL: String?) -> String? {
    guard let readerURL, let url = URL(string: readerURL), url.scheme?.lowercased() == "https" else { return nil }
    return url.host?.lowercased()
  }

  public static func stays(_ url: URL, onReaderHost host: String) -> Bool {
    url.scheme?.lowercased() == "https" && url.host?.lowercased() == host
  }

  public static func opensOutside(_ url: URL) -> Bool {
    switch url.scheme?.lowercased() {
    case "https", "mailto": true
    default: false
    }
  }
}

public enum RemoteReaderNavigation: Equatable, Sendable {
  case allow
  case cancel
  case showPage(String?, fragment: String?, version: Int?)
  case openArtifact(RemoteArtifactLink)
  case openOutside(URL)
}

public struct RemoteReaderNavigationRequest: Sendable {
  public let url: URL
  public let mainFrame: Bool
  public let userActivated: Bool

  public init(url: URL, mainFrame: Bool, userActivated: Bool) {
    self.url = url
    self.mainFrame = mainFrame
    self.userActivated = userActivated
  }
}

public struct RemoteReaderPolicy: Equatable, Sendable {
  public let readerHost: String
  public let shareID: String?
  public let initial: URL?
  public let origin: URL?

  public init(readerURL: String?, initial: URL?, origin: URL?) {
    readerHost = RemoteArtifactReading.readerHost(readerURL) ?? ""
    shareID = readerURL.flatMap(Self.shareID(in:))
    self.initial = initial
    self.origin = origin
  }

  public static func shareID(in readerURL: String) -> String? {
    guard let url = URL(string: readerURL) else { return nil }
    let parts = url.path.split(separator: "/").map(String.init)
    guard parts.count >= 2, parts[0] == "p", !parts[1].isEmpty else { return nil }
    return parts[1]
  }

  public func decide(_ request: RemoteReaderNavigationRequest) -> RemoteReaderNavigation {
    let url = request.url
    switch url.scheme?.lowercased() {
    case "about", "data", "blob":
      return request.mainFrame ? .cancel : .allow
    default:
      break
    }
    let onHost = !readerHost.isEmpty && RemoteArtifactReading.stays(url, onReaderHost: readerHost)
    if !request.mainFrame {
      if request.userActivated, let artifact = otherArtifact(url) { return artifact }
      if request.userActivated && !onHost {
        return RemoteArtifactReading.opensOutside(url) ? .openOutside(url) : .cancel
      }
      return ["https", "http"].contains(url.scheme?.lowercased()) ? .allow : .cancel
    }
    if let initial, Self.withoutFragment(url) == Self.withoutFragment(initial) {
      return .allow
    }
    guard request.userActivated else { return .cancel }
    if onHost, let shareID, let link = RemoteArtifactLink.classify(url, origin: origin), link.ref == .share(shareID) {
      if link.comment != nil { return .openArtifact(link) }
      return .showPage(link.pageID, fragment: link.fragment, version: link.version)
    }
    return otherArtifact(url) ?? (RemoteArtifactReading.opensOutside(url) ? .openOutside(url) : .cancel)
  }

  private func otherArtifact(_ url: URL) -> RemoteReaderNavigation? {
    guard let link = RemoteArtifactLink.classify(url, origin: origin) else { return nil }
    if case .share(let share) = link.ref {
      let fromReader = !readerHost.isEmpty && RemoteArtifactReading.stays(url, onReaderHost: readerHost)
      let fromOrigin = origin.map { AgnesRedirectGuard.sameOrigin(url, $0) } ?? false
      guard fromReader || fromOrigin, share != shareID else { return nil }
    }
    return .openArtifact(link)
  }

  private static func withoutFragment(_ url: URL) -> String {
    var components = URLComponents(url: url, resolvingAgainstBaseURL: false)
    components?.fragment = nil
    return components?.string ?? url.absoluteString
  }
}

public enum ArtifactLinkScope {
  public static func belongs(_ url: URL, origin: URL?, readerHost: String?) -> RemoteArtifactLink? {
    guard let link = RemoteArtifactLink.classify(url, origin: origin) else { return nil }
    guard case .share = link.ref else { return link }
    let fromOrigin = origin.map { AgnesRedirectGuard.sameOrigin(url, $0) } ?? false
    let fromReader = readerHost.map { RemoteArtifactReading.stays(url, onReaderHost: $0) } ?? false
    return fromOrigin || fromReader ? link : nil
  }
}
