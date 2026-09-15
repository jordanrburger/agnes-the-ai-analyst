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
}
