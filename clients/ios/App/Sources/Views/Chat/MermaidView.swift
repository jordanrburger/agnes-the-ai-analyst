import AgnesCore
import JavaScriptCore
import SwiftUI

final class MermaidRenderer: @unchecked Sendable {
  static let shared = MermaidRenderer()
  static let maxSourceBytes = 50_000
  static let maxOutputBytes = 2_000_000
  static let deadline: TimeInterval = 2

  private final class Worker: @unchecked Sendable {
    let queue = DispatchQueue(label: "com.keboola.agnes.mermaid", qos: .userInitiated)
    private var context: JSContext?
    private var broken = false

    func render(_ code: String) -> String? {
      guard let context = prepared() else { return nil }
      context.exception = nil
      context.setObject(code, forKeyedSubscript: "__agnesDiagramSource" as NSString)
      context.setObject(MermaidRenderer.maxOutputBytes, forKeyedSubscript: "__agnesDiagramLimit" as NSString)
      let result = context.evaluateScript(
        """
        (function () {
          try {
            var out = __agnesPele.render(__agnesDiagramSource, { fontFamily: "-apple-system, system-ui, sans-serif" });
            return typeof out.svg === "string" && out.svg.length <= __agnesDiagramLimit ? out.svg : null;
          } catch (error) {
            return null;
          }
        })()
        """)
      guard context.exception == nil, let result, result.isString,
        let length = result.objectForKeyedSubscript("length"), length.isNumber,
        length.toDouble() <= Double(MermaidRenderer.maxOutputBytes)
      else { return nil }
      guard let svg = result.toString(), !svg.isEmpty, svg.utf8.count <= MermaidRenderer.maxOutputBytes else {
        return nil
      }
      return svg
    }

    private func prepared() -> JSContext? {
      if let context { return context }
      guard !broken, let url = Bundle.main.url(forResource: "pele.global", withExtension: "js"),
        let script = try? String(contentsOf: url, encoding: .utf8), let fresh = JSContext()
      else {
        broken = true
        return nil
      }
      fresh.name = "Agnes diagrams"
      fresh.evaluateScript(script + "\n;globalThis.__agnesPele = pele;")
      guard fresh.exception == nil, fresh.objectForKeyedSubscript("__agnesPele")?.isObject == true else {
        broken = true
        return nil
      }
      context = fresh
      return fresh
    }
  }

  private final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<String?, Never>?

    init(_ continuation: CheckedContinuation<String?, Never>) { self.continuation = continuation }

    func resume(_ value: String?) -> Bool {
      lock.lock()
      let pending = continuation
      continuation = nil
      lock.unlock()
      pending?.resume(returning: value)
      return pending != nil
    }
  }

  private let lock = NSLock()
  private var worker = Worker()
  private let cache: NSCache<NSString, NSString> = {
    let cache = NSCache<NSString, NSString>()
    cache.countLimit = 30
    cache.totalCostLimit = 8 * 1024 * 1024
    return cache
  }()

  func render(_ code: String) async -> String? {
    guard code.utf8.count <= Self.maxSourceBytes else { return nil }
    if let cached = cache.object(forKey: code as NSString) { return cached as String }
    let current = currentWorker()
    let svg: String? = await withCheckedContinuation { continuation in
      let once = Once(continuation)
      current.queue.async { _ = once.resume(current.render(code)) }
      DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + Self.deadline) {
        if once.resume(nil) { self.abandon(current) }
      }
    }
    if let svg { cache.setObject(svg as NSString, forKey: code as NSString, cost: svg.utf8.count) }
    return svg
  }

  private func currentWorker() -> Worker {
    lock.lock()
    defer { lock.unlock() }
    return worker
  }

  private func abandon(_ stuck: Worker) {
    lock.lock()
    if worker === stuck { worker = Worker() }
    lock.unlock()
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
      if let svg {
        SvgBlock(
          source: svg, copyText: "```mermaid\n\(code)\n```", label: ChatText.diagram, mode: .diagram,
          extraStyle: DiagramTheme.style(dark: colorScheme == .dark), fallbackLanguage: "mermaid",
          fallbackContent: code)
      } else if failed {
        CodeBlockView(language: "mermaid", content: code)
      } else {
        SvgPlaceholder()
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
