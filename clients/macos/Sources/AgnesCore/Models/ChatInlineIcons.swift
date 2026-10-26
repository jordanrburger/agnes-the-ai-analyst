import Foundation

public enum ChatInlineIcons {
  public static let symbols: [String: String] = [
    "arrow-down": "arrow.down", "arrow-left": "arrow.left", "arrow-right": "arrow.right",
    "arrow-up": "arrow.up", "ban": "nosign", "bell": "bell", "book-open": "book",
    "bookmark": "bookmark", "box": "shippingbox", "calendar": "calendar",
    "chart-bar": "chart.bar", "chart-line": "chart.xyaxis.line", "chart-pie": "chart.pie",
    "check": "checkmark", "circle-alert": "exclamationmark.circle",
    "circle-check": "checkmark.circle", "circle-help": "questionmark.circle",
    "circle-x": "xmark.circle", "clock": "clock", "cloud": "cloud", "copy": "doc.on.doc",
    "database": "cylinder", "download": "arrow.down.circle",
    "external-link": "arrow.up.forward.square", "eye": "eye", "file": "doc",
    "file-text": "doc.text", "filter": "line.3.horizontal.decrease", "flag": "flag",
    "folder": "folder", "gauge": "gauge.with.dots.needle.50percent",
    "git-branch": "arrow.triangle.branch", "globe": "globe", "hand": "hand.raised",
    "hard-drive": "internaldrive", "history": "clock.arrow.circlepath",
    "hourglass": "hourglass", "info": "info.circle", "key": "key", "layers": "square.3.layers.3d",
    "lightbulb": "lightbulb", "link": "link", "list": "list.bullet",
    "list-checks": "checklist", "lock": "lock", "mail": "envelope", "minus": "minus",
    "package": "shippingbox", "pause": "pause", "pencil": "pencil", "pin": "pin",
    "play": "play", "plus": "plus", "refresh-cw": "arrow.clockwise", "rocket": "paperplane",
    "search": "magnifyingglass", "server": "server.rack", "settings": "gearshape",
    "shield": "shield", "sparkles": "sparkles", "star": "star", "table": "tablecells",
    "trash-2": "trash", "trending-down": "chart.line.downtrend.xyaxis",
    "trending-up": "chart.line.uptrend.xyaxis", "triangle-alert": "exclamationmark.triangle",
    "upload": "arrow.up.circle", "user": "person", "users": "person.2",
    "workflow": "point.3.connected.trianglepath.dotted", "wrench": "wrench.adjustable",
    "x": "xmark", "zap": "bolt",
  ]

  public enum Segment: Equatable {
    case text(String)
    case icon(String)
  }

  private static let token = try? NSRegularExpression(pattern: "`?icon:([a-z0-9]+(?:-[a-z0-9]+)*)`?")

  public static func segments(_ source: String) -> [Segment] {
    guard let token else { return [.text(source)] }
    var result: [Segment] = []
    var cursor = source.startIndex
    let range = NSRange(source.startIndex..., in: source)
    for match in token.matches(in: source, range: range) {
      guard let whole = Range(match.range, in: source), let nameRange = Range(match.range(at: 1), in: source)
      else { continue }
      guard let symbol = symbols[String(source[nameRange])] else { continue }
      if cursor < whole.lowerBound { result.append(.text(String(source[cursor..<whole.lowerBound]))) }
      result.append(.icon(symbol))
      cursor = whole.upperBound
    }
    if cursor < source.endIndex { result.append(.text(String(source[cursor...]))) }
    return result.isEmpty ? [.text(source)] : result
  }
}
