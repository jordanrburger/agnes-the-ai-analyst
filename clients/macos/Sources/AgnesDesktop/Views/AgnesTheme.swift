import AppKit
import SwiftUI

/// Shared visual vocabulary for the native macOS client.
///
/// The palette deliberately follows Agnes' light web surface: a cool canvas,
/// quiet white cards, slate text, and a single sky-blue action color.
enum AgnesTheme {
  static let canvas = Color(light: "f3f6fa", dark: "0c1224")
  static let surface = Color(light: "ffffff", dark: "141a30")
  static let surfaceMuted = Color(light: "f5f7fb", dark: "1c2440")
  static let surfaceSunken = Color(light: "eaeef2", dark: "1a2038")
  static let border = Color(light: "e2e8f0", dark: "283255")
  static let divider = Color(light: "edf2f8", dark: "1f2845")
  static let text = Color(light: "0f172a", dark: "f3f6ff")
  static let textSecondary = Color(light: "475569", dark: "b9c1d8")
  static let textMuted = Color(light: "5c6b80", dark: "939bb6")
  static let textDisabled = Color(light: "94a3b8", dark: "4a5168")

  static let primaryHex = "0369a1"
  static let primaryLightHex = "e0f2fe"

  static let action = Color(light: primaryHex, dark: "7dd3fc")
  static let actionHover = Color(light: "075985", dark: "bae6fd")
  static let actionFill = Color(light: primaryHex, dark: "38bdf8")
  static let actionFillHover = Color(light: "075985", dark: "7dd3fc")
  static let actionInk = Color(light: "ffffff", dark: "0c1224")
  static let actionTint = Color(light: primaryLightHex, dark: "38bdf8", darkOpacity: 0.16)
  static let selectedInk = Color(light: "075985", dark: "7dd3fc")

  static let assistant = Color(light: "0284c7", dark: "38bdf8")
  static let assistantHover = Color(light: "0369a1", dark: "7dd3fc")
  static let assistantSoft = Color(light: "e0f2fe", dark: "38bdf8", darkOpacity: 0.16)
  static let assistantLine = Color(light: "bae6fd", dark: "38bdf8", darkOpacity: 0.4)
  static let userBubble = Color(light: "f0f9ff", dark: "1c2440")

  static let hoverWash = text.opacity(0.055)
  static let pressedWash = text.opacity(0.095)

  static let successBackground = Color(light: "e6f6f4", dark: "86e1a3", darkOpacity: 0.14)
  static let successInk = Color(light: "0f766e", dark: "86e1a3")
  static let warnBackground = Color(light: "fff7e8", dark: "ffd970", darkOpacity: 0.14)
  static let warnInk = Color(light: "b45309", dark: "ffd970")
  static let warnIcon = Color(light: "d47206", dark: "ffd970")
  static let dangerBackground = Color(light: "feecec", dark: "ff9b9b", darkOpacity: 0.14)
  static let dangerInk = Color(light: "d12222", dark: "ff9b9b")
  static let infoBackground = Color(light: "f0f9ff", dark: "7dd3fc", darkOpacity: 0.14)
  static let infoInk = Color(light: "075985", dark: "7dd3fc")

  static let agentTileBackground = Color(light: "ecfdf5", dark: "10b981", darkOpacity: 0.16)
  static let agentTileInk = Color(light: "047857", dark: "6ee7b7")
  static let agentTileSize: CGFloat = 38

  static let cardRadius: CGFloat = 10
  static let controlRadius: CGFloat = 10
  static let rowRadius: CGFloat = 8
  static let menuRadius: CGFloat = 16
  static let bubbleRadius: CGFloat = 16
  static let composerRadius: CGFloat = 26
  static let heroComposerRadius: CGFloat = 28
  static let heroComposerMinHeight: CGFloat = 56
  static let sendButtonSize: CGFloat = 44
  static let readingColumnWidth: CGFloat = 880
  static let userBubbleWidthFraction: CGFloat = 0.82
  static let orbSize: CGFloat = 64
  static let railOrbSize: CGFloat = 30
  static let compactSpacing: CGFloat = 8
  static let spacing: CGFloat = 16
  static let sectionSpacing: CGFloat = 24
  static let inspectorWidth: CGFloat = 300

  static let railWidth: CGFloat = 240
  static let railCollapsedWidth: CGFloat = 56
  static let railRowHeight: CGFloat = 30

  static let pageTitleFont = font(size: 22, weight: .semibold)
  static let heroFont = font(size: 28, weight: .bold)
  static let heroTracking: CGFloat = -0.4
  static let sectionLabelFont = font(size: 11, weight: .semibold)
  static let sectionLabelTracking: CGFloat = 0.44
  static let railRowFont = font(size: 13, weight: .medium)
  static let railRowSelectedFont = font(size: 13, weight: .semibold)
  static let metaFont = font(size: 12)
  static let bodyFont = font(size: 13)

  /// `--ds-kind-*` per Library kind, resolved for the paper theme's actual
  /// `--ds-resource-*` aliases (`design-tokens.css` lines ~360-536) — NOT
  /// the illustrative hexes in the task brief, which named a different,
  /// non-existent token set. An unknown kind uses the neutral one so a
  /// newer server's section still renders (spec 5, unknown values); the
  /// fallback hex is `--ds-text-muted`, also used verbatim elsewhere in
  /// this theme.
  ///
  /// This is the ONE key set for `LibraryRow.kind` — `kindColor(for:)` and
  /// `systemImage(forKind:)` below both switch on exactly these eight
  /// strings, so the two can no longer recognise disjoint kinds the way
  /// `AgnesTheme`'s colour switch (`"files"`) and `LibraryView`'s old icon
  /// switch (`"file"`/`"artifact"`/`"collection"`) did. Sourced from the
  /// strings actually asserted elsewhere in this client
  /// (`LibraryBrowseModel.capabilitiesKinds`, `AgnesThemeTests`) — the
  /// CLI's own wire vocabulary is a different track's deliverable and
  /// cannot be settled here.
  static let kindKeys = [
    "data_package", "files", "data_app", "recipe", "memory_domain", "skill", "plugin",
    "agent_template",
  ]
  static let kindFallbackHex = "64748b"

  /// Non-optional: the old `String?` never returned `nil` (its `default:`
  /// produced the fallback), which made
  /// `XCTAssertNotNil(kindColorHex(for:))` vacuous — it passed against a
  /// switch body reduced to `default:` alone. The fallback is now the
  /// function's own honest return value for an unrecognised kind, not an
  /// unreachable `nil` case a caller has to unwrap around.
  static func kindColorHex(for kind: String) -> String {
    switch kind {
    case "data_package": "0f5f5c"
    case "files": "92590a"
    case "data_app": "1f6b32"
    case "recipe": "86216f"
    case "memory_domain": "b0246a"
    case "skill": "6d28d9"
    case "plugin": "1857b8"
    case "agent_template": "4338ca"
    default: kindFallbackHex
    }
  }

  static func kindColor(for kind: String) -> Color {
    Color(hex: kindColorHex(for: kind))
  }

  /// SF Symbol per Library kind — the sibling switch to
  /// `kindColorHex(for:)`, sharing `kindKeys` so the two cannot drift onto
  /// different kind vocabularies again. Moved here from `LibraryView` so
  /// there is exactly one place that knows what a `LibraryRow.kind` is.
  static func systemImage(forKind kind: String) -> String {
    switch kind {
    case "data_package": "cylinder.split.1x2"
    case "files": "doc.text"
    case "data_app": "app.badge"
    case "recipe": "list.bullet.rectangle"
    case "memory_domain": "brain"
    case "skill": "wand.and.stars"
    case "plugin": "puzzlepiece.extension"
    case "agent_template": "cpu"
    default: "questionmark.circle"
    }
  }

  static func font(size: CGFloat, weight: Font.Weight = .regular) -> Font {
    .system(size: size, weight: weight)
  }

  static func monoFont(size: CGFloat) -> Font {
    .system(size: size, design: .monospaced)
  }

  static let actionGradient = LinearGradient(
    colors: [actionFill, actionFillHover],
    startPoint: .top,
    endPoint: .bottom
  )

  static var mark: Image {
    guard
      let url = resourceURL(named: "AgnesOrb", withExtension: "png"),
      let image = NSImage(contentsOf: url)
    else {
      return Image(systemName: "sparkles")
    }
    return Image(nsImage: image)
  }

  static func resourceURL(
    named name: String, withExtension ext: String, in main: Bundle = .main
  ) -> URL? {
    let bundleName = "AgnesDesktop_AgnesDesktop.bundle"
    for base in [main.resourceURL, main.bundleURL] {
      guard let bundleURL = base?.appendingPathComponent(bundleName),
        let bundle = Bundle(url: bundleURL),
        let url = bundle.url(forResource: name, withExtension: ext)
      else { continue }
      return url
    }
    return nil
  }
}

extension Color {
  /// A 6-digit RGB hex string, no `#` — matches how the web's design tokens
  /// are quoted (`design-tokens.css`), so a token can be copied verbatim.
  ///
  /// Every caller today is a compile-time
  /// string literal already verified against `design-tokens.css`, so a
  /// malformed value would be a typo in this file, not untrusted input —
  /// but `Scanner` used to fail silently (a short or non-hex string left
  /// `value` at 0, rendering opaque black with no signal). A plain `assert`
  /// is a
  /// no-op in a release build, so a malformed token would still silently
  /// render black in production. This is now `precondition`, which traps in
  /// every build configuration — this initialiser is still not meant for
  /// non-literal input, and a release build must fail loudly rather than
  /// ship a wrong colour unnoticed.
  init(hex: String) {
    self.init(nsColor: NSColor(hex: hex))
  }

  init(light: String, dark: String, darkOpacity: CGFloat = 1) {
    let lightColor = NSColor(hex: light)
    let darkColor = NSColor(hex: dark).withAlphaComponent(darkOpacity)
    self.init(
      nsColor: NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? darkColor : lightColor
      })
  }
}

extension NSColor {
  convenience init(hex: String) {
    var value: UInt64 = 0
    let scanned = Scanner(string: hex).scanHexInt64(&value)
    precondition(
      scanned && hex.count == 6,
      "Color(hex:) expects a 6-digit hex string with no '#', got \(hex.debugDescription)")
    self.init(
      srgbRed: CGFloat((value & 0xFF0000) >> 16) / 255,
      green: CGFloat((value & 0x00FF00) >> 8) / 255,
      blue: CGFloat(value & 0x0000FF) / 255,
      alpha: 1)
  }
}

struct AgnesCardModifier: ViewModifier {
  var padding: CGFloat

  func body(content: Content) -> some View {
    content
      .padding(padding)
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius)
          .stroke(AgnesTheme.border, lineWidth: 1)
      }
  }
}

struct AgnesClickableCardModifier: ViewModifier {
  var padding: CGFloat
  @State private var isHovered = false

  func body(content: Content) -> some View {
    content
      .padding(padding)
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius)
          .stroke(isHovered ? AgnesTheme.action : AgnesTheme.border, lineWidth: 1)
      }
      .shadow(color: .black.opacity(isHovered ? 0.08 : 0), radius: 8, y: 2)
      .onHover { isHovered = $0 }
      .animation(.easeOut(duration: 0.12), value: isHovered)
  }
}

struct AgnesHoverRowModifier: ViewModifier {
  var isSelected: Bool
  @State private var isHovered = false

  func body(content: Content) -> some View {
    content
      .background(
        isSelected ? AgnesTheme.actionTint : (isHovered ? AgnesTheme.hoverWash : .clear),
        in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius)
      )
      .onHover { isHovered = $0 }
  }
}

extension View {
  func agnesCard(padding: CGFloat = AgnesTheme.spacing) -> some View {
    modifier(AgnesCardModifier(padding: padding))
  }

  func agnesClickableCard(padding: CGFloat = AgnesTheme.spacing) -> some View {
    modifier(AgnesClickableCardModifier(padding: padding))
  }

  func agnesRowHighlight(isSelected: Bool) -> some View {
    modifier(AgnesHoverRowModifier(isSelected: isSelected))
  }

  func agnesSectionLabel() -> some View {
    font(AgnesTheme.sectionLabelFont)
      .tracking(AgnesTheme.sectionLabelTracking)
      .textCase(.uppercase)
      .foregroundStyle(AgnesTheme.textMuted)
  }
}

struct AgnesPrimaryButtonStyle: ButtonStyle {
  @Environment(\.isEnabled) private var isEnabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(AgnesTheme.font(size: 13, weight: .semibold))
      .foregroundStyle(AgnesTheme.actionInk)
      .padding(.horizontal, AgnesTheme.spacing)
      .padding(.vertical, 8)
      .background(
        configuration.isPressed ? AgnesTheme.actionFillHover : AgnesTheme.actionFill,
        in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius)
      )
      .opacity(isEnabled ? 1 : 0.45)
      .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
  }
}

struct AgnesSecondaryButtonStyle: ButtonStyle {
  @Environment(\.isEnabled) private var isEnabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(AgnesTheme.font(size: 13, weight: .medium))
      .foregroundStyle(AgnesTheme.text)
      .padding(.horizontal, AgnesTheme.spacing)
      .padding(.vertical, 8)
      .background(
        configuration.isPressed ? AgnesTheme.pressedWash : AgnesTheme.surface,
        in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius)
      )
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.controlRadius).stroke(AgnesTheme.border, lineWidth: 1)
      }
      .opacity(isEnabled ? 1 : 0.45)
      .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
  }
}
