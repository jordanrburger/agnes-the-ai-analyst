import Foundation

public struct UserBlocks: Equatable, Sendable {
  public struct About: Equatable, Sendable {
    public let kind: String
    public let label: String
    public let url: String?
  }

  public struct AskContext: Equatable, Sendable {
    public let kind: String
    public let label: String
    public let id: String
  }

  public struct View: Equatable, Sendable {
    public let title: String
    public let state: String
  }

  public var artifacts: [String] = []
  public var run: String?
  public var about: About?
  public var askContext: AskContext?
  public var view: View?
  public var files: [String] = []
  public var quote: String?
  public var question: String
  public var rewritten = false

  public var hasChips: Bool {
    !artifacts.isEmpty || run != nil || about != nil || askContext != nil || view != nil || !files.isEmpty
      || quote != nil
  }

  static let fenceBegin = "<<<UNTRUSTED_ARTIFACT_CONTENT "
  static let fenceEnd = "<<<END_UNTRUSTED_ARTIFACT_CONTENT "
  static let selectionLead = "Selection from the document"
  static let attachedLead = "Attached artifacts"
  static let runLead = "About a scheduled run"
  static let dayLead = "About an item from the person's day"
  static let workingCopyLead = "From the workflow's diagram editor"
  static let uploadLine = try? NSRegularExpression(
    pattern:
      "^\\[Attached (image|file): (uploads/[^\\]\\n]+?) — (?:open it with the Read tool|read it from your working directory) before answering\\.\\]$"
  )
  static let contextLine = try? NSRegularExpression(
    pattern:
      "^About the (artifact|agent|table|collection|document|metric|code) “([^\\n]+)” \\((artifact|agent|table|collection|document|metric|code) id: ([^\\n)]+)\\)\\n\\n"
  )
  static let viewLine = try? NSRegularExpression(pattern: "^\\[Your view of “([^”\\n]{1,120})”: ([^\\n]{1,1200})\\]\\n\\n")

  public static func parse(_ text: String) -> UserBlocks {
    let attached = splitAttached(text)
    let afterAttached = attached?.question ?? text
    let afterCopy = splitWorkingCopy(afterAttached) ?? afterAttached
    let run = splitRun(afterCopy)
    let afterRun = run?.question ?? afterCopy
    let day = run == nil ? splitDay(afterRun) : nil
    let afterDay = day?.question ?? afterRun
    let viewFirst = splitView(afterDay)
    let afterViewFirst = viewFirst?.question ?? afterDay
    let asked = splitAskContext(afterViewFirst)
    let afterAskedRaw = asked?.question ?? afterViewFirst
    let viewAfter = viewFirst == nil ? splitView(afterAskedRaw) : nil
    let afterAsked = viewAfter?.question ?? afterAskedRaw
    let uploads = splitUploads(afterAsked)
    let afterUploads = uploads.files.isEmpty ? afterAsked : uploads.rest
    let selection = splitSelection(afterUploads)
    let viewInQuote = selection != nil && viewFirst == nil && viewAfter == nil ? splitView(selection!.question) : nil
    return UserBlocks(
      artifacts: attached?.titles ?? [],
      run: run?.run,
      about: day?.about,
      askContext: asked?.context,
      view: viewFirst?.view ?? viewAfter?.view ?? viewInQuote?.view,
      files: uploads.files,
      quote: selection?.quote,
      question: viewInQuote?.question ?? selection?.question ?? afterUploads,
      rewritten: attached != nil || run != nil || day != nil || !uploads.files.isEmpty)
  }

  static func fenced(_ text: String, lead: String) -> (payload: [String: JSONValue], question: String)? {
    guard text.hasPrefix(lead), let open = text.range(of: "\n" + fenceBegin) else { return nil }
    let nonceStart = open.upperBound
    guard let nonceEnd = text.range(of: ">>>", range: nonceStart..<text.endIndex) else { return nil }
    let nonce = text[nonceStart..<nonceEnd.lowerBound]
    let closeLine = "\n\(fenceEnd)\(nonce)>>>"
    guard let close = text.range(of: closeLine, range: nonceEnd.lowerBound..<text.endIndex) else { return nil }
    let bodyStart = text.index(nonceEnd.upperBound, offsetBy: 1, limitedBy: close.lowerBound) ?? close.lowerBound
    guard let data = String(text[bodyStart..<close.lowerBound]).data(using: .utf8),
      let payload = (try? JSONDecoder().decode(JSONValue.self, from: data))?.objectValue
    else { return nil }
    var question = String(text[close.upperBound...])
    while question.hasPrefix("\n") { question.removeFirst() }
    return (payload, question)
  }

  static func artifactLabel(ref: String, title: String?, version: Int?) -> String {
    let trimmed = title?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    let base = trimmed.isEmpty ? "Artifact \(ref)" : trimmed
    let shown = base.count > 60 ? String(base.prefix(59)) + "…" : base
    return version.map { "\(shown) · v\($0)" } ?? shown
  }

  static func splitAttached(_ text: String) -> (titles: [String], question: String)? {
    guard let parsed = fenced(text, lead: attachedLead), let list = parsed.payload["artifacts"]?.arrayValue,
      !list.isEmpty
    else { return nil }
    var titles: [String] = []
    for item in list {
      guard let ref = item["ref"]?.stringValue else { return nil }
      titles.append(artifactLabel(ref: ref, title: item["title"]?.stringValue, version: item["version"]?.intValue))
    }
    return (titles, parsed.question)
  }

  static func splitWorkingCopy(_ text: String) -> String? {
    guard let parsed = fenced(text, lead: workingCopyLead), parsed.payload["artifact_id"]?.stringValue != nil,
      parsed.payload["yaml"]?.stringValue != nil
    else { return nil }
    return parsed.question
  }

  static func splitRun(_ text: String) -> (run: String, question: String)? {
    guard let parsed = fenced(text, lead: runLead), let runID = parsed.payload["run_id"]?.stringValue else { return nil }
    let headline = parsed.payload["headline"]?.stringValue ?? ""
    return (headline.isEmpty ? runID : headline, parsed.question)
  }

  static func splitDay(_ text: String) -> (about: About, question: String)? {
    guard let parsed = fenced(text, lead: dayLead), let title = parsed.payload["title"]?.stringValue,
      let kind = parsed.payload["kind"]?.stringValue, kind == "meeting" || kind == "issue"
    else { return nil }
    let key = kind == "issue" ? parsed.payload["key"]?.stringValue ?? "" : ""
    let rawURL = parsed.payload["url"]?.stringValue
    let url = rawURL.flatMap { $0.hasPrefix("https://") ? $0 : nil }
    var start = ""
    if kind == "meeting", parsed.payload["all_day"]?.boolValue != true,
      let raw = parsed.payload["start"]?.stringValue
    {
      start = startTime(raw)
    }
    let label = [key, title, start].filter { !$0.isEmpty }.joined(separator: " · ")
    return (About(kind: kind, label: label, url: url), parsed.question)
  }

  static func startTime(_ raw: String) -> String {
    let parser = ISO8601DateFormatter()
    parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let plain = ISO8601DateFormatter()
    guard let date = parser.date(from: raw) ?? plain.date(from: raw) else { return raw }
    let formatter = DateFormatter()
    formatter.dateStyle = .medium
    formatter.timeStyle = .short
    return formatter.string(from: date)
  }

  static func splitSelection(_ text: String) -> (quote: String, question: String)? {
    guard let parsed = fenced(text, lead: selectionLead), let quote = parsed.payload["quote"]?.stringValue else {
      return nil
    }
    return (quote, parsed.question)
  }

  static func splitAskContext(_ text: String) -> (context: AskContext, question: String)? {
    guard let contextLine,
      let match = contextLine.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
      let whole = Range(match.range, in: text),
      let kind = Range(match.range(at: 1), in: text).map({ String(text[$0]) }),
      let again = Range(match.range(at: 3), in: text).map({ String(text[$0]) }), kind == again,
      let label = Range(match.range(at: 2), in: text).map({ String(text[$0]) }),
      let id = Range(match.range(at: 4), in: text).map({ String(text[$0]) })
    else { return nil }
    let question = String(text[whole.upperBound...])
    guard !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
    return (AskContext(kind: kind, label: label, id: id.trimmingCharacters(in: .whitespaces)), question)
  }

  static func splitView(_ text: String) -> (view: View, question: String)? {
    guard let viewLine,
      let match = viewLine.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
      let whole = Range(match.range, in: text),
      let title = Range(match.range(at: 1), in: text).map({ String(text[$0]) }),
      let state = Range(match.range(at: 2), in: text).map({ String(text[$0]) })
    else { return nil }
    let question = String(text[whole.upperBound...])
    guard !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
    return (View(title: title, state: state), question)
  }

  static func splitUploads(_ text: String) -> (files: [String], rest: String) {
    var files: [String] = []
    var kept: [String] = []
    var afterLine = false
    for line in text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init) {
      let trimmed = line.trimmingCharacters(in: .whitespaces)
      if let uploadLine,
        let match = uploadLine.firstMatch(in: trimmed, range: NSRange(trimmed.startIndex..., in: trimmed)),
        let pathRange = Range(match.range(at: 2), in: trimmed)
      {
        let path = trimmed[pathRange]
        files.append(path.split(separator: "/").last.map(String.init) ?? String(path))
        while let last = kept.last, last.trimmingCharacters(in: .whitespaces).isEmpty { kept.removeLast() }
        afterLine = true
      } else if afterLine, trimmed.isEmpty {
        continue
      } else {
        afterLine = false
        kept.append(line)
      }
    }
    return (files, kept.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines))
  }
}
