import AgnesCore
import JavaScriptCore
import SwiftUI

final class MermaidRenderer: @unchecked Sendable {
  static let shared = MermaidRenderer()
  static let maxSourceLength = 50_000

  private let queue = DispatchQueue(label: "com.keboola.agnes.mermaid", qos: .userInitiated)
  private var context: JSContext?
  private var unavailable = false
  private let cache = NSCache<NSString, NSString>()

  func render(_ code: String) async -> String? {
    await withCheckedContinuation { continuation in
      queue.async { continuation.resume(returning: self.renderNow(code)) }
    }
  }

  private func renderNow(_ code: String) -> String? {
    guard code.count <= Self.maxSourceLength else { return nil }
    if let cached = cache.object(forKey: code as NSString) { return cached as String }
    guard let context = prepared() else { return nil }
    context.exception = nil
    context.setObject(code, forKeyedSubscript: "__agnesDiagramSource" as NSString)
    let result = context.evaluateScript(
      """
      (function () {
        try {
          var out = __agnesPele.render(__agnesDiagramSource, { fontFamily: "-apple-system, system-ui, sans-serif" });
          return typeof out.svg === "string" ? out.svg : null;
        } catch (error) {
          return null;
        }
      })()
      """)
    guard context.exception == nil, let result, result.isString, let svg = result.toString(), !svg.isEmpty else {
      return nil
    }
    cache.setObject(svg as NSString, forKey: code as NSString)
    return svg
  }

  private func prepared() -> JSContext? {
    if let context { return context }
    guard !unavailable, let url = Bundle.main.url(forResource: "pele.global", withExtension: "js"),
      let script = try? String(contentsOf: url, encoding: .utf8), let fresh = JSContext()
    else {
      unavailable = true
      return nil
    }
    fresh.name = "Agnes diagrams"
    fresh.evaluateScript(script + "\n;globalThis.__agnesPele = pele;")
    guard fresh.exception == nil, fresh.objectForKeyedSubscript("__agnesPele")?.isObject == true else {
      unavailable = true
      return nil
    }
    context = fresh
    return fresh
  }
}

enum DiagramTheme {
  static func style(dark: Bool) -> String {
    func hex(_ color: PaletteColor) -> String { "#" + (dark ? color.dark : color.light) }
    let vars: [(String, String)] = [
      ("bg", hex(AgnesPalette.surface)),
      ("fg", hex(AgnesPalette.text)),
      ("muted", hex(AgnesPalette.textMuted)),
      ("line", hex(AgnesPalette.textMuted)),
      ("surface", hex(AgnesPalette.surfaceMuted)),
      ("surface-alt", hex(AgnesPalette.surfaceSunken)),
      ("border", hex(AgnesPalette.border)),
      ("accent", hex(AgnesPalette.action)),
      ("radius", "6px"),
    ]
    return vars.map { "--pele-\($0.0): \($0.1)" }.joined(separator: "; ")
  }
}

struct MermaidView: View {
  let code: String
  @Environment(\.colorScheme) private var colorScheme
  @State private var svg: String?
  @State private var failed = false

  var body: some View {
    Group {
      if let svg,
        let sanitized = SanitizedSvgCache.shared.sanitize(
          svg, mode: .diagram, extraStyle: DiagramTheme.style(dark: colorScheme == .dark))
      {
        SvgFigure(svg: sanitized, source: "```mermaid\n\(code)\n```", label: ChatText.diagram)
      } else if failed || svg != nil {
        CodeBlockView(language: "mermaid", content: code)
      } else {
        ProgressView()
          .frame(maxWidth: .infinity, minHeight: 120)
          .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
      }
    }
    .task(id: code) {
      failed = false
      svg = nil
      let rendered = await MermaidRenderer.shared.render(code)
      guard !Task.isCancelled else { return }
      if let rendered { svg = rendered } else { failed = true }
    }
  }
}
