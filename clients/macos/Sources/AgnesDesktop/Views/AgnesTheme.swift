import AgnesCore
import AppKit
import SwiftUI

/// Shared visual vocabulary for the native macOS client.
///
/// The palette deliberately follows Agnes' light web surface: a cool canvas,
/// quiet white cards, slate text, and a single sky-blue action color.
enum AgnesTheme {
  static let canvas = Color(AgnesPalette.canvas)
  static let surface = Color(AgnesPalette.surface)
  static let surfaceMuted = Color(AgnesPalette.surfaceMuted)
  static let surfaceSunken = Color(AgnesPalette.surfaceSunken)
  static let border = Color(AgnesPalette.border)
  static let divider = Color(AgnesPalette.divider)
  static let text = Color(AgnesPalette.text)
  static let textSecondary = Color(AgnesPalette.textSecondary)
  static let textMuted = Color(AgnesPalette.textMuted)
  static let textDisabled = Color(AgnesPalette.textDisabled)

  static let action = Color(AgnesPalette.action)
  static let actionHover = Color(AgnesPalette.actionHover)
  static let actionFill = Color(AgnesPalette.actionFill)
  static let actionFillHover = Color(AgnesPalette.actionFillHover)
  static let actionInk = Color(AgnesPalette.actionInk)
  static let actionTint = Color(AgnesPalette.actionTint)
  static let selectedInk = Color(AgnesPalette.selectedInk)

  static let assistant = Color(AgnesPalette.assistant)
  static let assistantHover = Color(AgnesPalette.assistantHover)
  static let assistantSoft = Color(AgnesPalette.assistantSoft)
  static let assistantLine = Color(AgnesPalette.assistantLine)
  static let userBubble = Color(AgnesPalette.userBubble)

  static let hoverWash = text.opacity(0.055)
  static let pressedWash = text.opacity(0.095)

  static let successBackground = Color(AgnesPalette.successBackground)
  static let successInk = Color(AgnesPalette.successInk)
  static let warnBackground = Color(AgnesPalette.warnBackground)
  static let warnInk = Color(AgnesPalette.warnInk)
  static let warnIcon = Color(AgnesPalette.warnIcon)
  static let dangerBackground = Color(AgnesPalette.dangerBackground)
  static let dangerInk = Color(AgnesPalette.dangerInk)
  static let infoBackground = Color(AgnesPalette.infoBackground)
  static let infoInk = Color(AgnesPalette.infoInk)

  static let agentTileBackground = Color(AgnesPalette.agentTileBackground)
  static let agentTileInk = Color(AgnesPalette.agentTileInk)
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

  static func kindColor(for kind: String) -> Color {
    Color(hex: AgnesPalette.kindColorHex(for: kind))
  }

  /// SF Symbol per Library kind — the sibling switch to
  /// `AgnesPalette.kindColorHex(for:)`, sharing `AgnesPalette.kindKeys` so the two cannot drift onto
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

  init(_ token: PaletteColor) {
    self.init(light: token.light, dark: token.dark, darkOpacity: CGFloat(token.darkOpacity))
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
    guard let color = RGBColor(hex: hex) else {
      preconditionFailure(
        "Color(hex:) expects a 6-digit hex string with no '#', got \(hex.debugDescription)")
    }
    self.init(srgbRed: CGFloat(color.red), green: CGFloat(color.green), blue: CGFloat(color.blue), alpha: 1)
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
