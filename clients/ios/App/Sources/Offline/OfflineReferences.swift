import Foundation

enum OfflineResource: Hashable, Sendable {
  case library(String)
  case font(String)
  case designSheet(String)
  case asset(share: String, sha256: String)

  var path: String {
    switch self {
    case .library(let name): "/_static/\(name)"
    case .font(let name): "/_static/fonts/\(name)"
    case .designSheet(let ref): "/ds/\(ref)/css"
    case .asset(let share, let sha256): "/p/\(share)/assets/\(sha256)"
    }
  }

  var isText: Bool {
    switch self {
    case .library, .designSheet: true
    case .font(let name): name.hasSuffix(".css")
    case .asset: false
    }
  }

  static func parse(_ path: String, share: String) -> OfflineResource? {
    let parts = path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
    guard parts.first == "" else { return nil }
    switch parts.count {
    case 3 where parts[1] == "_static":
      return isName(parts[2]) && parts[2].contains(".") ? .library(parts[2]) : nil
    case 4 where parts[1] == "_static" && parts[2] == "fonts":
      return parts[3] == "fonts.css" ? .font("fonts.css") : nil
    case 5 where parts[1] == "_static" && parts[2] == "fonts":
      return isSlug(parts[3]) && parts[4].hasSuffix(".woff2") && isSlug(String(parts[4].dropLast(6)))
        ? .font("\(parts[3])/\(parts[4])") : nil
    case 4 where parts[1] == "ds" && parts[3] == "css":
      return isName(parts[2]) ? .designSheet(parts[2]) : nil
    case 5 where parts[1] == "p" && parts[2] == share && parts[3] == "assets":
      return isSHA256(parts[4]) ? .asset(share: share, sha256: parts[4]) : nil
    default:
      return nil
    }
  }

  static func isSHA256(_ value: String) -> Bool {
    value.utf8.count == 64 && value.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
  }

  private static func isName(_ value: String) -> Bool {
    !value.isEmpty && value.utf8.count <= 128 && !value.allSatisfy { $0 == "." }
      && value.utf8.allSatisfy { isAlphanumeric($0) || $0 == 45 || $0 == 46 || $0 == 95 || $0 == 126 }
  }

  private static func isSlug(_ value: String) -> Bool {
    !value.isEmpty
      && value.utf8.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 45 }
  }

  private static func isAlphanumeric(_ byte: UInt8) -> Bool {
    (48...57).contains(byte) || (65...90).contains(byte) || (97...122).contains(byte)
  }
}

struct OfflineScan: Equatable, Sendable {
  var resources: [OfflineResource] = []
  var unsupported = 0
}

struct OfflineOwner: Equatable, Sendable {
  let artifactID: String
  let share: String
}

enum OfflineBytes {
  struct Cleaned: Sendable {
    let data: Data
    let tokens: [OfflineResource: String]
  }

  private static let assetToken = try! NSRegularExpression(
    pattern: #"(/p/([A-Za-z0-9_-]{1,128})/assets/([0-9a-f]{64}))\?t=([A-Za-z0-9_.~%=-]+)"#)
  private static let signedToken = try! NSRegularExpression(
    pattern: #"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}"#)
  private static let reference = try! NSRegularExpression(
    pattern: #"(?<![A-Za-z0-9_.~%/:&?>-])(/(?:_static|ds|p)/[A-Za-z0-9_.~/-]+)(\?[^"'`)\s,<>\\]*)?"#)
  private static let sheetLink = try! NSRegularExpression(
    pattern: #"url\(\s*["']?([^"')\s]+)|@import\s+["']([^"']+)"#, options: .caseInsensitive)
  private static let reserved = try! NSRegularExpression(
    pattern: #"(?<![A-Za-z0-9_.~%/:&?>-])/(?:_static|p/[A-Za-z0-9_-]{1,128}/assets)/[^"'`)\s,<>?#]*"#)

  static func cleaned(_ data: Data, code: String?, owner: OfflineOwner) throws -> Cleaned {
    guard let text = String(data: data, encoding: .isoLatin1) else { throw OfflineRefusal.credential }
    let source = text as NSString
    let whole = NSRange(location: 0, length: source.length)
    var tokens: [OfflineResource: String] = [:]
    let matches = assetToken.matches(in: text, range: whole)
    for match in matches {
      let share = source.substring(with: match.range(at: 2))
      let sha256 = source.substring(with: match.range(at: 3))
      let token = source.substring(with: match.range(at: 4))
      guard let claims = claims(token), claims["typ"] as? String == "artasset", claims["h"] as? String == sha256 else {
        throw OfflineRefusal.credential
      }
      guard share == owner.share else { continue }
      guard claims["art"] as? String == owner.artifactID else { throw OfflineRefusal.credential }
      tokens[.asset(share: share, sha256: sha256)] = token
    }
    guard !matches.isEmpty else {
      try screen(text, code: code)
      return Cleaned(data: data, tokens: [:])
    }
    let stripped = assetToken.stringByReplacingMatches(in: text, range: whole, withTemplate: "$1")
    try screen(stripped, code: code)
    guard let bytes = stripped.data(using: .isoLatin1) else { throw OfflineRefusal.credential }
    return Cleaned(data: bytes, tokens: tokens)
  }

  static func pageRefs(_ data: Data, share: String, excluding: Set<String> = [], limit: Int) -> [String] {
    guard let text = String(data: data, encoding: .isoLatin1),
      let pattern = try? NSRegularExpression(pattern: "/p/\(share)/pages/([A-Za-z0-9_-]{1,128})")
    else { return [] }
    let plain = OfflineEscapes.full(text)
    let source = plain as NSString
    var seen = excluding
    var refs: [String] = []
    pattern.enumerateMatches(in: plain, range: NSRange(location: 0, length: source.length)) { match, _, stop in
      guard refs.count < limit, !Task.isCancelled else {
        stop.pointee = true
        return
      }
      guard let match else { return }
      let ref = source.substring(with: match.range(at: 1))
      if seen.insert(ref).inserted { refs.append(ref) }
    }
    return refs
  }

  static func screen(_ data: Data) throws {
    guard let text = String(data: data, encoding: .isoLatin1) else { throw OfflineRefusal.credential }
    try screen(text, code: nil)
  }

  private static func screen(_ text: String, code: String?) throws {
    let whole = NSRange(location: 0, length: (text as NSString).length)
    guard signedToken.firstMatch(in: text, range: whole) == nil else { throw OfflineRefusal.credential }
    if let code, !code.isEmpty, text.contains(code) { throw OfflineRefusal.credential }
  }

  private static func claims(_ token: String) -> [String: Any]? {
    let parts = token.split(separator: ".", omittingEmptySubsequences: false)
    guard parts.count == 3 else { return nil }
    var body = parts[1].replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    while body.count % 4 != 0 { body += "=" }
    return Data(base64Encoded: body).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
  }

  static func scan(_ data: Data, share: String, readerHost: String, sheetAt path: String? = nil) -> OfflineScan {
    guard let text = String(data: data, encoding: .isoLatin1) else { return OfflineScan(unsupported: 1) }
    var scan = OfflineScan()
    var seen: Set<OfflineResource> = []
    var pinnedSheets: Set<String> = []
    func take(_ candidate: String, query: String?) {
      guard let resource = OfflineResource.parse(candidate, share: share) else { return }
      if case .designSheet = resource, let query {
        if pinnedSheets.insert(candidate + query).inserted { scan.unsupported += 1 }
        return
      }
      if seen.insert(resource).inserted { scan.resources.append(resource) }
    }
    for variant in OfflineEscapes.variants(text) {
      let source = variant as NSString
      for match in reference.matches(in: variant, range: NSRange(location: 0, length: source.length)) {
        var candidate = source.substring(with: match.range(at: 1))
        let query = match.range(at: 2)
        if query.location == NSNotFound { while let last = candidate.last, last == "." { candidate.removeLast() } }
        take(candidate, query: query.location == NSNotFound ? nil : source.substring(with: query))
      }
    }
    let plain = OfflineEscapes.full(text)
    let source = plain as NSString
    let whole = NSRange(location: 0, length: source.length)
    for prefix in ["/_static/", "/ds/", "/p/\(share)/assets/"] {
      var start = 0
      let needle = "https://\(readerHost)\(prefix)"
      while true {
        let found = source.range(
          of: needle, options: .caseInsensitive, range: NSRange(location: start, length: source.length - start))
        guard found.location != NSNotFound else { break }
        scan.unsupported += 1
        start = found.location + found.length
      }
    }
    if path == nil {
      for match in reserved.matches(in: plain, range: whole) {
        var candidate = source.substring(with: match.range)
        while let last = candidate.last, last == "." || last == ";" || last == "&" { candidate.removeLast() }
        if OfflineResource.parse(candidate, share: share) == nil { scan.unsupported += 1 }
      }
    }
    guard let path, !path.isEmpty, let base = URL(string: "https://reader.invalid\(path)") else { return scan }
    for match in sheetLink.matches(in: plain, range: whole) {
      let group = match.range(at: 1).location == NSNotFound ? 2 : 1
      let raw = source.substring(with: match.range(at: group))
      guard !raw.hasPrefix("/"), !raw.contains(":"),
        let url = URL(string: raw, relativeTo: base)?.absoluteURL, url.host == "reader.invalid",
        let components = URLComponents(url: url, resolvingAgainstBaseURL: false)
      else { continue }
      take(components.percentEncodedPath, query: components.percentEncodedQuery)
    }
    return scan
  }
}

enum OfflineEscapes {
  private static let script = try! NSRegularExpression(
    pattern: #"\\(?:u\{([0-9A-Fa-f]{1,6})\}|u([0-9A-Fa-f]{4})|x([0-9A-Fa-f]{2})|([0-3]?[0-7]{1,2})|(\r\n|[\r\n])|(.))"#)
  private static let sheet = try! NSRegularExpression(
    pattern: #"\\(?:([0-9A-Fa-f]{1,6})(?:\r\n|[ \t\r\n\f])?|(\r\n|[\r\n\f])|(.))"#)
  private static let markup = try! NSRegularExpression(
    pattern: #"&(?:#[xX]([0-9A-Fa-f]{1,6})|#([0-9]{1,7})|(sol|lowbar|UnderBar|period|hyphen|dash|quot|apos|amp|lpar|rpar|equals|Tab|NewLine|colon|commat|num|quest));?"#)
  private static let names: [String: String] = [
    "sol": "/", "lowbar": "_", "UnderBar": "_", "period": ".", "hyphen": "-", "dash": "-", "quot": "\"", "apos": "'",
    "amp": "&", "lpar": "(", "rpar": ")", "equals": "=", "Tab": "\t", "NewLine": "\n", "colon": ":", "commat": "@",
    "num": "#", "quest": "?",
  ]

  static func variants(_ text: String) -> [String] {
    let plain = inMarkup(text)
    var variants = [text]
    if plain != text { variants.append(plain) }
    for base in variants where base.contains("\\") {
      variants.append(inScript(base))
      variants.append(inSheet(base))
    }
    return variants
  }

  static func full(_ text: String) -> String { inScript(inMarkup(text)) }

  private static func inMarkup(_ text: String) -> String {
    guard text.contains("&") else { return text }
    return replace(text, markup) { source, match in
      scalar(source, match, 1, radix: 16) ?? scalar(source, match, 2, radix: 10)
        ?? group(source, match, 3).flatMap { names[$0] }
    }
  }

  private static func inScript(_ text: String) -> String {
    guard text.contains("\\") else { return text }
    return replace(text, script) { source, match in
      scalar(source, match, 1, radix: 16) ?? scalar(source, match, 2, radix: 16)
        ?? scalar(source, match, 3, radix: 16) ?? scalar(source, match, 4, radix: 8)
        ?? (group(source, match, 5) == nil ? group(source, match, 6).map(literal) : "")
    }
  }

  private static func inSheet(_ text: String) -> String {
    replace(text, sheet) { source, match in
      scalar(source, match, 1, radix: 16) ?? (group(source, match, 2) == nil ? group(source, match, 3) : "")
    }
  }

  private static func literal(_ character: String) -> String {
    switch character {
    case "n": "\n"
    case "r": "\r"
    case "t": "\t"
    case "b", "f", "v": " "
    default: character
    }
  }

  private static func group(_ source: NSString, _ match: NSTextCheckingResult, _ index: Int) -> String? {
    let range = match.range(at: index)
    return range.location == NSNotFound ? nil : source.substring(with: range)
  }

  private static func scalar(_ source: NSString, _ match: NSTextCheckingResult, _ index: Int, radix: Int) -> String? {
    group(source, match, index).flatMap { UInt32($0, radix: radix) }
      .map { Unicode.Scalar($0).map { String(Character($0)) } ?? "\u{FFFD}" }
  }

  private static func replace(
    _ text: String, _ pattern: NSRegularExpression, _ value: (NSString, NSTextCheckingResult) -> String?
  ) -> String {
    let source = text as NSString
    var out = ""
    var position = 0
    for match in pattern.matches(in: text, range: NSRange(location: 0, length: source.length)) {
      out += source.substring(with: NSRange(location: position, length: match.range.location - position))
      out += value(source, match) ?? source.substring(with: match.range)
      position = match.range.location + match.range.length
    }
    return out + source.substring(from: position)
  }
}
