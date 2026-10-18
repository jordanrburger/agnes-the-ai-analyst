import AppKit
import Foundation

/// Opens `instance.web_url` + a server-provided path in the user's browser.
/// The desktop never hardcodes a host and never appends credentials
/// (spec 5.6); a path that is not a relative web path is refused.
public enum WebLinkOpener {
  public static func url(webUrl: String?, path: String) -> URL? {
    guard let webUrl, let base = URL(string: webUrl),
      base.scheme == "https" || base.scheme == "http"
    else { return nil }
    guard isSafeRelativePath(path), let host = base.host, !host.isEmpty,
      let url = URL(string: path, relativeTo: base)?.absoluteURL,
      url.scheme == base.scheme, url.host == host, url.port == base.port,
      url.user == nil, url.password == nil
    else { return nil }
    return url
  }

  public static func isSafeRelativePath(_ path: String) -> Bool {
    guard isSafeShape(path) else { return false }
    let routed = path.prefix { $0 != "?" && $0 != "#" }
    guard let decoded = String(routed).removingPercentEncoding else { return false }
    return isSafeShape(decoded) && !routed.contains("@") && !decoded.contains("@")
  }

  private static func isSafeShape(_ path: String) -> Bool {
    let scalars = Array(path.unicodeScalars)
    guard scalars.count >= 1, scalars[0] == "/" else { return false }
    if scalars.count > 1, scalars[1] == "/" || scalars[1] == "\\" { return false }
    return !scalars.contains { scalar in
      scalar == "\\" || CharacterSet.controlCharacters.contains(scalar)
        || CharacterSet.whitespacesAndNewlines.contains(scalar)
    }
  }

  /// `opener` is a seam, not a production knob: every caller uses the
  /// default (`NSWorkspace.shared.open`), and a test that needs to observe
  /// or suppress the actual launch passes its own recording closure instead
  /// of calling this with the real `NSWorkspace` — see `LinkOpeningGuardTests`,
  /// which fails the suite if any test file references `NSWorkspace` directly.
  @discardableResult
  public static func open(
    webUrl: String?, path: String, opener: (URL) -> Bool = { NSWorkspace.shared.open($0) }
  ) -> Bool {
    guard let url = url(webUrl: webUrl, path: path) else { return false }
    return opener(url)
  }

  public static func artifactURL(_ candidate: String?, readerHost: String?, webUrl: String?) -> URL? {
    guard let candidate, let url = URL(string: candidate), url.scheme?.lowercased() == "https",
      url.user == nil, url.password == nil, let host = url.host?.lowercased(), !host.isEmpty
    else { return nil }
    let instanceHost = webUrl.flatMap(URL.init(string:))?.host?.lowercased()
    let allowed = [readerHost?.lowercased(), instanceHost].compactMap { $0 }.filter { !$0.isEmpty }
    guard allowed.contains(host) else { return nil }
    return url
  }

  @discardableResult
  public static func openArtifact(
    _ candidate: String?, readerHost: String?, webUrl: String?,
    opener: (URL) -> Bool = { NSWorkspace.shared.open($0) }
  ) -> Bool {
    guard let url = artifactURL(candidate, readerHost: readerHost, webUrl: webUrl) else {
      return false
    }
    return opener(url)
  }
}
