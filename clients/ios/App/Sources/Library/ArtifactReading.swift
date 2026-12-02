import AgnesCore
import Foundation

enum ArtifactReading {
  static func embedURL(
    readerURL: String, version: Int, pageID: String?, code: EmbedCode, fragment: String? = nil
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
      base += "/pages/\(AgnesAPI.segment(pageID))"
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

  static func pinned(_ readerURL: URL, version: Int?) -> URL {
    guard let version, version > 0,
      var components = URLComponents(url: readerURL, resolvingAgainstBaseURL: false)
    else { return readerURL }
    var path = components.percentEncodedPath
    while path.hasSuffix("/") { path.removeLast() }
    components.percentEncodedPath = "\(path)/v/\(version)"
    return components.url ?? readerURL
  }

  static func readerHost(_ readerURL: String?) -> String? {
    guard let readerURL, let url = URL(string: readerURL), url.scheme?.lowercased() == "https" else { return nil }
    return url.host?.lowercased()
  }

  static func destination(_ url: URL) -> String {
    if let host = url.host, !host.isEmpty { return host }
    let components = URLComponents(url: url, resolvingAgainstBaseURL: false)
    return "\(components?.scheme ?? ""):\(components?.percentEncodedPath ?? "")"
  }

  static func stays(_ url: URL, onReaderHost host: String) -> Bool {
    url.scheme?.lowercased() == "https" && url.host?.lowercased() == host
  }

  static func opensOutside(_ url: URL) -> Bool {
    switch url.scheme?.lowercased() {
    case "https", "mailto", "tel": true
    default: false
    }
  }
}

enum ReaderNavigation: Equatable {
  case allow
  case cancel
  case showPage(String?, fragment: String?, version: Int?)
  case openArtifact(ArtifactLink)
  case openOutside(URL)

  var opens: Bool {
    switch self {
    case .allow, .cancel: false
    case .showPage, .openArtifact, .openOutside: true
    }
  }
}

struct ReaderNavigationRequest {
  let url: URL
  let mainFrame: Bool
  let userActivated: Bool
}

struct ReaderPolicy: Equatable {
  let readerHost: String
  let shareID: String?
  let initial: URL?
  let origin: URL?

  init(readerURL: String?, initial: URL?, origin: URL? = nil) {
    readerHost = ArtifactReading.readerHost(readerURL) ?? ""
    shareID = readerURL.flatMap(Self.shareID(in:))
    self.initial = initial
    self.origin = origin
  }

  static func shareID(in readerURL: String) -> String? {
    guard let url = URL(string: readerURL) else { return nil }
    let parts = url.path.split(separator: "/").map(String.init)
    guard parts.count >= 2, parts[0] == "p", !parts[1].isEmpty else { return nil }
    return parts[1]
  }

  func decide(_ request: ReaderNavigationRequest) -> ReaderNavigation {
    let url = request.url
    switch url.scheme?.lowercased() {
    case "about", "data", "blob":
      return request.mainFrame ? .cancel : .allow
    default:
      break
    }
    let onHost = !readerHost.isEmpty && ArtifactReading.stays(url, onReaderHost: readerHost)
    if !request.mainFrame {
      if request.userActivated, let artifact = otherArtifact(url) { return artifact }
      if request.userActivated && !onHost {
        return ArtifactReading.opensOutside(url) ? .openOutside(url) : .cancel
      }
      return ["https", "http"].contains(url.scheme?.lowercased()) ? .allow : .cancel
    }
    if let initial, Self.withoutFragment(url) == Self.withoutFragment(initial) {
      return .allow
    }
    guard request.userActivated else { return .cancel }
    if onHost, let shareID, let link = ArtifactLink.classify(url, origin: origin), link.ref == .share(shareID) {
      if link.comment != nil { return .openArtifact(link) }
      return .showPage(link.pageID, fragment: link.fragment, version: link.version)
    }
    return otherArtifact(url) ?? (ArtifactReading.opensOutside(url) ? .openOutside(url) : .cancel)
  }

  private func otherArtifact(_ url: URL) -> ReaderNavigation? {
    guard let link = ArtifactLink.classify(url, origin: origin) else { return nil }
    if case .share(let share) = link.ref {
      let fromReader = !readerHost.isEmpty && ArtifactReading.stays(url, onReaderHost: readerHost)
      let fromOrigin = origin.map { RedirectGuard.sameOrigin(url, $0) } ?? false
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

struct SnippetRun: Equatable, Sendable {
  let text: String
  let marked: Bool
}

enum SearchSnippet {
  static func runs(_ escaped: String) -> [SnippetRun] {
    var runs: [SnippetRun] = []
    var rest = Substring(escaped)
    var marked = false
    while !rest.isEmpty {
      let tag = marked ? "</mark>" : "<mark>"
      if let range = rest.range(of: tag, options: .caseInsensitive) {
        append(String(rest[..<range.lowerBound]), marked: marked, to: &runs)
        rest = rest[range.upperBound...]
        marked.toggle()
      } else {
        append(String(rest), marked: marked, to: &runs)
        rest = ""
      }
    }
    return runs
  }

  static func plain(_ escaped: String) -> String {
    runs(escaped).map(\.text).joined()
  }

  private static func append(_ raw: String, marked: Bool, to runs: inout [SnippetRun]) {
    let text = unescape(stripTags(raw))
    guard !text.isEmpty else { return }
    if let last = runs.last, last.marked == marked {
      runs[runs.count - 1] = SnippetRun(text: last.text + text, marked: marked)
    } else {
      runs.append(SnippetRun(text: text, marked: marked))
    }
  }

  private static func stripTags(_ raw: String) -> String {
    var out = ""
    var inTag = false
    for character in raw {
      if character == "<" {
        inTag = true
      } else if character == ">", inTag {
        inTag = false
      } else if !inTag {
        out.append(character)
      }
    }
    return out
  }

  private static let entities: [String: String] = [
    "amp": "&", "lt": "<", "gt": ">", "quot": "\"", "apos": "'", "nbsp": "\u{00A0}",
  ]

  static func unescape(_ raw: String) -> String {
    guard raw.contains("&") else { return raw }
    var out = ""
    var index = raw.startIndex
    while index < raw.endIndex {
      let character = raw[index]
      guard character == "&",
        let semicolon = raw[index...].prefix(12).firstIndex(of: ";")
      else {
        out.append(character)
        index = raw.index(after: index)
        continue
      }
      let name = String(raw[raw.index(after: index)..<semicolon])
      if let decoded = decode(entity: name) {
        out += decoded
        index = raw.index(after: semicolon)
      } else {
        out.append(character)
        index = raw.index(after: index)
      }
    }
    return out
  }

  private static func decode(entity name: String) -> String? {
    if let named = entities[name.lowercased()] { return named }
    guard name.hasPrefix("#") else { return nil }
    let digits = name.dropFirst()
    let value: UInt32?
    if digits.first == "x" || digits.first == "X" {
      value = UInt32(digits.dropFirst(), radix: 16)
    } else {
      value = UInt32(digits, radix: 10)
    }
    guard let value, value != 0, let scalar = Unicode.Scalar(value) else { return nil }
    return String(Character(scalar))
  }
}

struct ArtifactOpenings: Equatable {
  private var counted: String?

  mutating func counts(_ artifactID: String?) -> Bool {
    guard let artifactID, artifactID != counted else { return false }
    counted = artifactID
    return true
  }
}

enum RelativeStamp {
  static func text(_ iso: String?, now: Date = Date(), calendar: Calendar = .current) -> String? {
    guard let iso, let date = parse(iso) else { return nil }
    return text(date: date, now: now, calendar: calendar)
  }

  static func text(date: Date, now: Date = Date(), calendar: Calendar = .current) -> String? {
    let seconds = now.timeIntervalSince(date)
    if seconds < 60 { return PhoneText.justNow }
    if seconds < 3600 { return PhoneText.minutesAgo(Int(seconds / 60)) }
    if calendar.isDate(date, inSameDayAs: now) { return PhoneText.hoursAgo(Int(seconds / 3600)) }
    if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
      calendar.isDate(date, inSameDayAs: yesterday)
    {
      return PhoneText.yesterday
    }
    let sameYear = calendar.component(.year, from: date) == calendar.component(.year, from: now)
    let style = sameYear
      ? Date.FormatStyle.dateTime.day().month(.abbreviated)
      : Date.FormatStyle.dateTime.day().month(.abbreviated).year()
    return date.formatted(style)
  }

  static func parse(_ iso: String) -> Date? {
    let normalized = iso.replacingOccurrences(of: " ", with: "T")
    if let date = ConversationTimeFormatting.parse(normalized) { return date }
    return ConversationTimeFormatting.parse(normalized + "Z")
  }
}
