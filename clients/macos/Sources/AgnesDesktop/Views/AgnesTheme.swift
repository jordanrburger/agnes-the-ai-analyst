import AppKit
import SwiftUI

/// Shared visual vocabulary for the native macOS client.
///
/// The palette deliberately follows Agnes' light web surface: a cool canvas,
/// quiet white cards, slate text, and a single sky-blue action color.
enum AgnesTheme {
  static let canvas = Color(red: 243 / 255, green: 246 / 255, blue: 250 / 255)
  static let surface = Color.white
  static let surfaceMuted = Color(red: 248 / 255, green: 250 / 255, blue: 252 / 255)
  static let text = Color(red: 15 / 255, green: 23 / 255, blue: 42 / 255)
  static let textSecondary = Color(red: 71 / 255, green: 85 / 255, blue: 105 / 255)
  static let textMuted = Color(red: 100 / 255, green: 116 / 255, blue: 139 / 255)
  static let border = Color(red: 226 / 255, green: 232 / 255, blue: 240 / 255)

  // Web tokens (spec 6, `design-tokens.css` `[data-theme="paper"]` — paper
  // is the default theme since Wave 0). The hex strings are kept next to
  // the colours so a test can assert the token value, not a float triple.
  static let primaryHex = "0284c7"
  static let primaryLightHex = "e0f2fe"
  static let primary = Color(hex: primaryHex)
  static let primaryLight = Color(hex: primaryLightHex)

  static let action = primary
  static let actionHover = Color(red: 3 / 255, green: 105 / 255, blue: 161 / 255)
  static let actionTint = primaryLight

  static let cardRadius: CGFloat = 14
  static let compactSpacing: CGFloat = 8
  static let spacing: CGFloat = 16
  static let sectionSpacing: CGFloat = 24
  /// The chat screen's inspector column width (round 1, Minor 5) — named
  /// once instead of repeated as a bare `300` in `ChatInspectorView.swift`.
  /// `sidebarWidth` is unused since Task 3 retired `ChatSidebarView.swift`
  /// (the rail is the one conversation list now); left for a future screen
  /// that needs the same 270 pt column rather than deleted outright.
  static let sidebarWidth: CGFloat = 270
  static let inspectorWidth: CGFloat = 300
  static let controlRadius: CGFloat = 9

  /// The rail's two widths and its row height — spec 6's web token
  /// alignment: "rail 240 / 56, row 34". (Review round 1, Minor 6: this was
  /// 32, matching neither the spec nor any grepped web token.)
  static let railWidth: CGFloat = 240
  static let railCollapsedWidth: CGFloat = 56
  static let railRowHeight: CGFloat = 34

  /// `--ds-kind-*` per Library kind, resolved for the paper theme's actual
  /// `--ds-resource-*` aliases (`design-tokens.css` lines ~360-536) — NOT
  /// the illustrative hexes in the task brief, which named a different,
  /// non-existent token set. An unknown kind uses the neutral one so a
  /// newer server's section still renders (spec 5, unknown values); the
  /// fallback hex is `--ds-text-muted`, also used verbatim elsewhere in
  /// this theme.
  static let kindFallbackHex = "64748b"
  static func kindColorHex(for kind: String) -> String? {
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
    Color(hex: kindColorHex(for: kind) ?? kindFallbackHex)
  }

  /// Inter when the system has it, the system face otherwise; always
  /// relative to a text style so Dynamic Type and the accessibility sizes
  /// enlarge the whole chrome (spec 6).
  static let preferredFontName = "Inter"
  static let usesRelativeFonts = true

  static func font(size: CGFloat, weight: Font.Weight = .regular, relativeTo style: Font.TextStyle)
    -> Font
  {
    if NSFont(name: preferredFontName, size: size) != nil {
      return .custom(preferredFontName, size: size, relativeTo: style).weight(weight)
    }
    return .system(size: size, weight: weight).leading(.standard)
  }

  static let headerGradient = LinearGradient(
    colors: [surface, Color(red: 247 / 255, green: 250 / 255, blue: 255 / 255)],
    startPoint: .top,
    endPoint: .bottom
  )

  static let actionGradient = LinearGradient(
    colors: [action, actionHover],
    startPoint: .top,
    endPoint: .bottom
  )

  /// A small repository-owned mark for native surfaces that need a brand cue.
  static var mark: Image {
    guard
      let url = Bundle.module.url(forResource: "AgnesMark", withExtension: "svg"),
      let image = NSImage(contentsOf: url)
    else {
      return Image(systemName: "sparkles")
    }
    return Image(nsImage: image)
  }
}

extension Color {
  /// A 6-digit RGB hex string, no `#` — matches how the web's design tokens
  /// are quoted (`design-tokens.css`), so a token can be copied verbatim.
  init(hex: String) {
    var value: UInt64 = 0
    Scanner(string: hex).scanHexInt64(&value)
    let r = Double((value & 0xFF0000) >> 16) / 255
    let g = Double((value & 0x00FF00) >> 8) / 255
    let b = Double(value & 0x0000FF) / 255
    self.init(red: r, green: g, blue: b)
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
      .shadow(color: .black.opacity(0.035), radius: 10, y: 3)
  }
}

extension View {
  func agnesCard(padding: CGFloat = AgnesTheme.spacing) -> some View {
    modifier(AgnesCardModifier(padding: padding))
  }
}

struct AgnesPrimaryButtonStyle: ButtonStyle {
  @Environment(\.isEnabled) private var isEnabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .subheadline))
      .foregroundStyle(.white)
      .padding(.horizontal, AgnesTheme.spacing)
      .padding(.vertical, 9)
      .background(AgnesTheme.actionGradient, in: RoundedRectangle(cornerRadius: 9))
      .opacity(isEnabled ? (configuration.isPressed ? 0.82 : 1) : 0.45)
      .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
  }
}

struct AgnesSecondaryButtonStyle: ButtonStyle {
  @Environment(\.isEnabled) private var isEnabled

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(AgnesTheme.font(size: 14, weight: .medium, relativeTo: .subheadline))
      .foregroundStyle(AgnesTheme.text)
      .padding(.horizontal, AgnesTheme.spacing)
      .padding(.vertical, 9)
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: 9))
      .overlay {
        RoundedRectangle(cornerRadius: 9).stroke(AgnesTheme.border, lineWidth: 1)
      }
      .opacity(isEnabled ? (configuration.isPressed ? 0.72 : 1) : 0.45)
      .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
  }
}
