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
    guard path.hasPrefix("/"), !path.hasPrefix("//") else { return nil }
    return URL(string: path, relativeTo: base)?.absoluteURL
  }

  @discardableResult
  public static func open(webUrl: String?, path: String) -> Bool {
    guard let url = url(webUrl: webUrl, path: path) else { return false }
    return NSWorkspace.shared.open(url)
  }
}
