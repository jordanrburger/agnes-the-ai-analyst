import Foundation

public struct SanitizedSvg: Equatable, Sendable {
  public let markup: String
  public let width: Double?
  public let height: Double?

  public var aspectRatio: Double? {
    guard let width, let height, width > 0, height > 0 else { return nil }
    return width / height
  }
}

public enum SvgSanitizer {
  public enum Mode: Sendable {
    case fence
    case diagram
  }

  static let forbiddenTags: Set<String> = [
    "script", "foreignobject", "animate", "animatemotion", "animatetransform", "set", "style",
  ]

  static let allowedTags: Set<String> = [
    "svg", "a", "altglyph", "altglyphdef", "altglyphitem", "circle", "clippath", "defs", "desc", "ellipse",
    "filter", "font", "g", "glyph", "glyphref", "hkern", "image", "line", "lineargradient", "marker", "mask",
    "metadata", "mpath", "path", "pattern", "polygon", "polyline", "radialgradient", "rect", "stop", "switch",
    "symbol", "text", "textpath", "title", "tref", "tspan", "view", "vkern", "use",
    "feblend", "fecolormatrix", "fecomponenttransfer", "fecomposite", "feconvolvematrix", "fediffuselighting",
    "fedisplacementmap", "fedistantlight", "fedropshadow", "feflood", "fefunca", "fefuncb", "fefuncg", "fefuncr",
    "fegaussianblur", "feimage", "femerge", "femergenode", "femorphology", "feoffset", "fepointlight",
    "fespecularlighting", "fespotlight", "fetile", "feturbulence",
  ]

  static let linkAttributes: Set<String> = ["href", "xlink:href"]
  static let maxClonedNodes = 20_000
  public static let maxDimension = 100_000.0
  public static let maxElements = 20_000

  public static func sanitize(_ svg: String, mode: Mode = .fence, extraStyle: String = "") -> SanitizedSvg? {
    guard let root = SvgTree.parse(svg), root.localName == "svg" else { return nil }
    clean(root, mode: mode)
    scopeReferences(root)
    let size = makeResponsive(root, extraStyle: extraStyle)
    return SanitizedSvg(markup: root.serialized(), width: size?.width, height: size?.height)
  }

  static func clean(_ element: SvgElement, mode: Mode) {
    element.attributes = element.attributes.compactMap { name, value in
      let lowered = name.lowercased()
      if lowered.hasPrefix("on") { return nil }
      if lowered.hasPrefix("xmlns:"), lowered != "xmlns:xlink" { return nil }
      if linkAttributes.contains(lowered) {
        return value.trimmingCharacters(in: .whitespaces).hasPrefix("#") ? (lowered, value) : nil
      }
      if lowered == "style" {
        let filtered = SvgStyleFilter.filter(value, allowCustomProperties: mode == .diagram)
        return filtered.isEmpty ? nil : (name, filtered)
      }
      return (name, value)
    }
    element.children = element.children.filter { child in
      guard case .element(let inner) = child else { return true }
      let local = inner.localName
      guard !forbiddenTags.contains(local), allowedTags.contains(local) else { return false }
      clean(inner, mode: mode)
      return true
    }
  }

  static let strictID = try? NSRegularExpression(pattern: "^[A-Za-z_][A-Za-z0-9_.-]*$")
  static let urlReference = try? NSRegularExpression(
    pattern: "url\\(\\s*(['\"]?)#([A-Za-z_][A-Za-z0-9_.-]*)\\1\\s*\\)", options: [.caseInsensitive])
  static let anyURL = try? NSRegularExpression(pattern: "url\\s*\\(|\\\\", options: [.caseInsensitive])

  static func isStrictID(_ value: String) -> Bool {
    guard let strictID else { return false }
    return strictID.firstMatch(in: value, range: NSRange(value.startIndex..., in: value)) != nil
  }

  static func references(name: String, value: String) -> [String]? {
    if linkAttributes.contains(name.lowercased()) {
      let trimmed = value.trimmingCharacters(in: .whitespaces)
      let id = trimmed.hasPrefix("#") ? String(trimmed.dropFirst()) : trimmed
      return trimmed.hasPrefix("#") && isStrictID(id) ? [id] : nil
    }
    let range = NSRange(value.startIndex..., in: value)
    let strict = (urlReference?.matches(in: value, range: range) ?? []).compactMap { match in
      Range(match.range(at: 2), in: value).map { String(value[$0]) }
    }
    let anything = anyURL?.numberOfMatches(in: value, range: range) ?? 0
    return anything == strict.count ? strict : nil
  }

  static func scopeReferences(_ root: SvgElement) {
    let elements = root.allElements()
    var byID: [String: SvgElement] = [:]
    for element in elements {
      guard let id = element.attribute("id") else { continue }
      if !isStrictID(id) || byID[id] != nil {
        element.removeAttribute("id")
      } else {
        byID[id] = element
      }
    }

    var ownReferences: [ObjectIdentifier: [(String, [String]?)]] = [:]
    var referencing = Set<ObjectIdentifier>()
    for element in elements {
      var refs: [(String, [String]?)] = []
      for (name, value) in element.attributes {
        let ids = references(name: name, value: value)
        if ids == nil || ids?.isEmpty == false { refs.append((name, ids)) }
      }
      guard !refs.isEmpty else { continue }
      ownReferences[ObjectIdentifier(element)] = refs
      var node: SvgElement? = element
      while let current = node {
        referencing.insert(ObjectIdentifier(current))
        node = current.parent
      }
    }

    for element in elements {
      for (attribute, ids) in ownReferences[ObjectIdentifier(element)] ?? [] {
        let rejected =
          ids == nil
          || ids!.contains { id in
            guard let target = byID[id] else { return true }
            return referencing.contains(ObjectIdentifier(target))
          }
        guard rejected else { continue }
        if element.localName == "use", linkAttributes.contains(attribute.lowercased()) {
          element.detach()
        } else {
          element.removeAttribute(attribute)
        }
      }
    }

    var targetSize: [ObjectIdentifier: Int] = [:]
    var cloned = 0
    for use in root.allElements() where use.localName == "use" {
      let href = use.attribute("href") ?? use.attribute("xlink:href") ?? ""
      let key = String(href.trimmingCharacters(in: .whitespaces).dropFirst())
      guard let target = byID[key], target.isAttached(to: root) else { continue }
      let size = targetSize[ObjectIdentifier(target)] ?? (target.allElements().count)
      targetSize[ObjectIdentifier(target)] = size
      cloned += size
      if cloned > maxClonedNodes { use.detach() }
    }

    let prefix = "svgf" + String(UUID().uuidString.prefix(8)).lowercased() + "-"
    for element in root.allElements() {
      element.attributes = element.attributes.map { name, value in
        if name == "id", !value.isEmpty { return (name, prefix + value) }
        if linkAttributes.contains(name.lowercased()) {
          let trimmed = value.trimmingCharacters(in: .whitespaces)
          return (name, trimmed.hasPrefix("#") ? "#" + prefix + trimmed.dropFirst() : trimmed)
        }
        guard let urlReference else { return (name, value) }
        let range = NSRange(value.startIndex..., in: value)
        let scoped = urlReference.stringByReplacingMatches(
          in: value, range: range, withTemplate: "url($1#\(prefix)$2$1)")
        return (name, scoped)
      }
    }
  }

  static func makeResponsive(_ root: SvgElement, extraStyle: String) -> (width: Double, height: Double)? {
    var size: (width: Double, height: Double)?
    if let box = root.attribute("viewBox")?.split(whereSeparator: { $0 == " " || $0 == "," || $0.isNewline || $0 == "\t" })
      .compactMap({ Double($0) }), box.count == 4, box.allSatisfy(\.isFinite), isDimension(box[2]),
      isDimension(box[3])
    {
      size = (box[2], box[3])
    } else if let width = pixelLength(root.attribute("width")), let height = pixelLength(root.attribute("height")) {
      size = (width, height)
      root.setAttribute("viewBox", "0 0 \(format(width)) \(format(height))")
    }
    let existing = (root.attribute("style") ?? "")
      .replacingOccurrences(of: "max-width:\\s*[^;\"]*;?\\s*", with: "", options: [.regularExpression, .caseInsensitive])
      .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
      .trimmingCharacters(in: .whitespaces)
    let declarations = existing.hasSuffix(";") ? String(existing.dropLast()) : existing
    root.removeAttribute("width")
    root.removeAttribute("height")
    root.removeAttribute("style")
    root.setAttribute("width", "100%")
    let maxWidth = size.map { "max-width: \(Int($0.width.rounded()))px" } ?? ""
    let style = [declarations, extraStyle, maxWidth].filter { !$0.isEmpty }.joined(separator: "; ")
    if !style.isEmpty { root.setAttribute("style", style) }
    return size
  }

  static func pixelLength(_ value: String?) -> Double? {
    guard var text = value?.trimmingCharacters(in: .whitespaces).lowercased(), !text.isEmpty else { return nil }
    if text.hasSuffix("px") { text.removeLast(2) }
    guard text.range(of: "^(\\d+(\\.\\d+)?|\\.\\d+)$", options: .regularExpression) != nil,
      let number = Double(text), isDimension(number)
    else { return nil }
    return number
  }

  static func isDimension(_ value: Double) -> Bool {
    value.isFinite && value > 0 && value <= maxDimension
  }

  static func format(_ value: Double) -> String {
    value.rounded() == value ? String(Int(value)) : String(value)
  }
}

public enum SvgStyleFilter {
  static let safeProperties: Set<String> = [
    "alignment-baseline", "baseline-shift", "clip-path", "clip-rule", "color", "display", "dominant-baseline",
    "fill", "fill-opacity", "fill-rule", "filter", "flood-color", "flood-opacity", "font", "font-family",
    "font-size", "font-style", "font-weight", "letter-spacing", "lighting-color", "marker", "marker-end",
    "marker-mid", "marker-start", "mask", "opacity", "paint-order", "shape-rendering", "stop-color",
    "stop-opacity", "stroke", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin",
    "stroke-miterlimit", "stroke-opacity", "stroke-width", "text-anchor", "text-decoration", "text-rendering",
    "vector-effect", "visibility", "word-spacing",
  ]

  static let diagramProperties: Set<String> = [
    "height", "direction", "text-transform", "rx", "ry", "max-width", "font-variant",
  ]

  static let safeFunction = try? NSRegularExpression(
    pattern:
      "(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\\([\\w\\s.,%+/-]*\\)|url\\(\\s*(['\"]?)#([A-Za-z_][A-Za-z0-9_.-]*)\\1\\s*\\)",
    options: [.caseInsensitive])
  static let customFunction = try? NSRegularExpression(
    pattern: "var\\(\\s*--[A-Za-z0-9_-]+\\s*(?:,[\\w\\s#.,%'\"+/-]*)?\\)", options: [.caseInsensitive])
  static let safeRemainder = try? NSRegularExpression(pattern: "^[\\w\\s#.,%'\"+/-]*$")

  public static func filter(_ style: String, allowCustomProperties: Bool = false) -> String {
    style.split(separator: ";").compactMap { declaration -> String? in
      guard let colon = declaration.firstIndex(of: ":") else { return nil }
      let property = declaration[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
      let value = declaration[declaration.index(after: colon)...].trimmingCharacters(in: .whitespaces)
      return isSafe(property: property, value: value, custom: allowCustomProperties) ? "\(property): \(value)" : nil
    }
    .joined(separator: "; ")
  }

  static func isSafe(property: String, value: String, custom: Bool) -> Bool {
    let allowed =
      safeProperties.contains(property)
      || (custom && (diagramProperties.contains(property) || property.range(of: "^--[A-Za-z0-9_-]+$", options: .regularExpression) != nil))
    guard allowed, let safeFunction, let safeRemainder else { return false }
    var rest = value
    for _ in 0..<(custom ? 4 : 1) {
      if custom, let customFunction {
        rest = customFunction.stringByReplacingMatches(
          in: rest, range: NSRange(rest.startIndex..., in: rest), withTemplate: "")
      }
      rest = safeFunction.stringByReplacingMatches(in: rest, range: NSRange(rest.startIndex..., in: rest), withTemplate: "")
    }
    return safeRemainder.firstMatch(in: rest, range: NSRange(rest.startIndex..., in: rest)) != nil
  }
}

final class SvgElement {
  let name: String
  var attributes: [(String, String)]
  var children: [SvgNode] = []
  weak var parent: SvgElement?

  init(name: String, attributes: [(String, String)]) {
    self.name = name
    self.attributes = attributes
  }

  var localName: String {
    (name.split(separator: ":").last.map(String.init) ?? name).lowercased()
  }

  func attribute(_ key: String) -> String? {
    attributes.first { $0.0 == key }?.1
  }

  func setAttribute(_ key: String, _ value: String) {
    if let index = attributes.firstIndex(where: { $0.0 == key }) {
      attributes[index].1 = value
    } else {
      attributes.append((key, value))
    }
  }

  func removeAttribute(_ key: String) {
    attributes.removeAll { $0.0 == key }
  }

  func detach() {
    guard let parent else { return }
    parent.children.removeAll { node in
      if case .element(let element) = node { return element === self }
      return false
    }
    self.parent = nil
  }

  func isAttached(to root: SvgElement) -> Bool {
    var node: SvgElement? = self
    while let current = node {
      if current === root { return true }
      node = current.parent
    }
    return false
  }

  func allElements() -> [SvgElement] {
    var result: [SvgElement] = [self]
    for child in children {
      if case .element(let element) = child { result += element.allElements() }
    }
    return result
  }

  func serialized() -> String {
    var out = "<\(name)"
    for (key, value) in attributes {
      out += " \(key)=\"\(SvgTree.escapeAttribute(value))\""
    }
    out += ">"
    for child in children {
      switch child {
      case .element(let element): out += element.serialized()
      case .text(let text): out += SvgTree.escapeText(text)
      }
    }
    return out + "</\(name)>"
  }
}

enum SvgNode {
  case element(SvgElement)
  case text(String)
}

enum SvgTree {
  static let maxBytes = 2_000_000

  static func parse(_ source: String) -> SvgElement? {
    guard let data = source.data(using: .utf8), data.count <= maxBytes else { return nil }
    let parser = XMLParser(data: data)
    parser.shouldProcessNamespaces = false
    parser.shouldReportNamespacePrefixes = false
    parser.shouldResolveExternalEntities = false
    let builder = Builder()
    parser.delegate = builder
    guard parser.parse(), !builder.failed else { return nil }
    return builder.root
  }

  static func escapeText(_ text: String) -> String {
    text.replacingOccurrences(of: "&", with: "&amp;")
      .replacingOccurrences(of: "<", with: "&lt;")
      .replacingOccurrences(of: ">", with: "&gt;")
  }

  static func escapeAttribute(_ text: String) -> String {
    escapeText(text).replacingOccurrences(of: "\"", with: "&quot;")
  }

  final class Builder: NSObject, XMLParserDelegate {
    var root: SvgElement?
    var stack: [SvgElement] = []
    var failed = false
    let maxElements = SvgSanitizer.maxElements
    var count = 0

    func parser(
      _ parser: XMLParser, didStartElement elementName: String, namespaceURI: String?, qualifiedName: String?,
      attributes attributeDict: [String: String] = [:]
    ) {
      count += 1
      if count > maxElements {
        failed = true
        parser.abortParsing()
        return
      }
      let element = SvgElement(
        name: elementName, attributes: attributeDict.sorted { $0.key < $1.key }.map { ($0.key, $0.value) })
      if let parent = stack.last {
        element.parent = parent
        parent.children.append(.element(element))
      } else if root == nil {
        root = element
      } else {
        failed = true
        parser.abortParsing()
        return
      }
      stack.append(element)
    }

    func parser(_ parser: XMLParser, didEndElement elementName: String, namespaceURI: String?, qualifiedName: String?) {
      _ = stack.popLast()
    }

    func parser(_ parser: XMLParser, foundCharacters string: String) {
      stack.last?.children.append(.text(string))
    }

    func parser(_ parser: XMLParser, foundCDATA CDATABlock: Data) {
      stack.last?.children.append(.text(String(decoding: CDATABlock, as: UTF8.self)))
    }

    func parser(_ parser: XMLParser, foundInternalEntityDeclarationWithName name: String, value: String?) {
      failed = true
      parser.abortParsing()
    }

    func parser(_ parser: XMLParser, parseErrorOccurred parseError: Error) {
      failed = true
    }
  }
}
