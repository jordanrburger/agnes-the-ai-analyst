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
  //
  // Deferred wave, B9 (Task 11 review, Minor 2): `primary`/`primaryLight`
  // used to be separate `Color` constants with no consumer of their own —
  // only `action`/`actionTint` aliased them, so the pair existed purely to
  // give the same colour two names. `action`/`actionTint` now build
  // directly from the hex constants below (still asserted by name in
  // `AgnesThemeTests.testGeometryAndPaletteMatchTheWebTokens`), and the
  // semantic names (what a caller reaches for: "the action colour") are
  // the only ones left — the raw web-token names were never referenced
  // outside this file.
  static let primaryHex = "0284c7"
  static let primaryLightHex = "e0f2fe"

  static let action = Color(hex: primaryHex)
  // Fix round 1, Minor 1: named next to its verified source, like its two
  // siblings, so a future review does not have to re-derive that this is
  // paper's `--ds-primary-dark` (`#0369a1`) rather than an unverified guess.
  static let actionHoverHex = "0369a1"
  static let actionHover = Color(hex: actionHoverHex)
  static let actionTint = Color(hex: primaryLightHex)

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
  ///
  /// Fix round 1 (I2): this is the ONE key set for `LibraryRow.kind` —
  /// `kindColor(for:)` and `systemImage(forKind:)` below both switch on
  /// exactly these eight strings, so the two can no longer recognise
  /// disjoint kinds the way `AgnesTheme`'s colour switch (`"files"`) and
  /// `LibraryView`'s old icon switch (`"file"`/`"artifact"`/`"collection"`)
  /// did. Sourced from the strings actually asserted elsewhere in this
  /// client (`LibraryBrowseModel.capabilitiesKinds`, `AgnesThemeTests`) —
  /// the CLI's own wire vocabulary is a different track's deliverable and
  /// cannot be settled here (review round 1, I2).
  static let kindKeys = [
    "data_package", "files", "data_app", "recipe", "memory_domain", "skill", "plugin",
    "agent_template",
  ]
  static let kindFallbackHex = "64748b"

  /// Non-optional (fix round 1, I3): the old `String?` never returned `nil`
  /// (its `default:` produced the fallback), which made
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

  /// SF Symbol per Library kind (fix round 1, I2) — the sibling switch to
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

  /// Inter when the system has it, the system face otherwise; always
  /// relative to a text style so Dynamic Type and the accessibility sizes
  /// enlarge the whole chrome (spec 6).
  static let preferredFontName = "Inter"
  static let usesRelativeFonts = true

  /// Web-role → macOS text-style anchor table (fix round 1, I1). Every
  /// literal point size this theme's call sites use maps to a
  /// `Font.TextStyle` whose OS-reported base size is monotonically
  /// non-decreasing as the literal size grows — verified against real
  /// `NSFont.preferredFont(forTextStyle:)` metrics in
  /// `AgnesThemeTests.testSizeStyleTableScalesMonotonically`, not assumed.
  /// (Review round 1, I1: 14 pt had been anchored to `.subheadline`, whose
  /// macOS base — 11 pt — sits BELOW the 13 pt `.body` anchor used for the
  /// 13 pt copy it is supposed to outrank; 14 pt now shares `.body` with
  /// 13 pt, which keeps both on the same growth curve and preserves their
  /// order at every Dynamic Type step.)
  static let sizeStyleTable: [(size: CGFloat, style: Font.TextStyle)] = [
    (11, .caption),
    (12, .footnote),
    (13, .body),
    (14, .body),
    (15, .headline),
    (16, .headline),
    (18, .title3),
    (20, .title2),
    (22, .title2),
    (24, .title),
    (25, .title),
    (27, .largeTitle),
    (28, .largeTitle),
  ]

  /// The OS-measured base point size for a `Font.TextStyle`, bridging to
  /// AppKit's `NSFont.TextStyle` (fix round 1, I1) — lets a test check
  /// `sizeStyleTable`'s ordering against what the system actually reports
  /// rather than an assumption about Apple's HIG sizes.
  static func referenceSize(for style: Font.TextStyle) -> CGFloat {
    let nsStyle: NSFont.TextStyle
    switch style {
    case .largeTitle: nsStyle = .largeTitle
    case .title: nsStyle = .title1
    case .title2: nsStyle = .title2
    case .title3: nsStyle = .title3
    case .headline: nsStyle = .headline
    case .subheadline: nsStyle = .subheadline
    case .body: nsStyle = .body
    case .callout: nsStyle = .callout
    case .footnote: nsStyle = .footnote
    case .caption: nsStyle = .caption1
    case .caption2: nsStyle = .caption2
    default: nsStyle = .body
    }
    return NSFont.preferredFont(forTextStyle: nsStyle, options: [:]).pointSize
  }

  /// Fix round 1 (C1): the fallback branch used to be
  /// `.system(size: size, weight: weight)` — exactly as fixed-size as the
  /// `.font(.system(size:))` calls this theme replaced, and it is the
  /// branch that actually runs on a stock Mac (Inter is not bundled — a
  /// recorded product decision, not an oversight — and is not present on a
  /// default macOS install). Per the coordinator's ruling, the fallback is
  /// now `Font.system(style).weight(weight)`: relative on BOTH branches, so
  /// Dynamic Type and the accessibility text sizes enlarge the whole
  /// chrome regardless of whether Inter is installed. `size` still selects
  /// which anchor a call site intends (via `sizeStyleTable`) but no longer
  /// participates in the fallback's own rendering.
  static func font(size: CGFloat, weight: Font.Weight = .regular, relativeTo style: Font.TextStyle)
    -> Font
  {
    if NSFont(name: preferredFontName, size: size) != nil {
      return .custom(preferredFontName, size: size, relativeTo: style).weight(weight)
    }
    return .system(style).weight(weight)
  }

  /// Fix round 1 (I5): the monospaced sibling to `font(size:weight:relativeTo:)`.
  /// `Font.custom(_:size:relativeTo:)` has no `design:` parameter — a custom
  /// face IS its design — so a `design:` argument on `font(...)` could only
  /// apply on the system-font branch, reproducing C1's split-behaviour bug a
  /// second time. Instead this is a dedicated function with its own named
  /// mono face and its own two-branch fallback, style-anchored on every
  /// branch: SF Mono (bundled with Xcode, common on developer Macs) → Menlo
  /// (always present) → `.system(style, design: .monospaced)`.
  static let preferredMonoFontName = "SF Mono"
  static let fallbackMonoFontName = "Menlo"

  static func monoFont(size: CGFloat, relativeTo style: Font.TextStyle) -> Font {
    if NSFont(name: preferredMonoFontName, size: size) != nil {
      return .custom(preferredMonoFontName, size: size, relativeTo: style)
    }
    if NSFont(name: fallbackMonoFontName, size: size) != nil {
      return .custom(fallbackMonoFontName, size: size, relativeTo: style)
    }
    return .system(style, design: .monospaced)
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
  ///
  /// Fix round 1, Minor 3 / deferred wave B9: every caller today is a
  /// compile-time string literal already verified against
  /// `design-tokens.css`, so a malformed value would be a typo in this
  /// file, not untrusted input — but `Scanner` used to fail silently (a
  /// short or non-hex string left `value` at 0, rendering opaque black with
  /// no signal). The review asked for "a precondition or return nil"; an
  /// `assert` (the round 1 fix) is a no-op in a release build, so a
  /// malformed token would still silently render black in production. This
  /// is now `precondition`, which traps in every build configuration —
  /// this initialiser is still not meant for non-literal input, and a
  /// release build must fail loudly rather than ship a wrong colour
  /// unnoticed.
  init(hex: String) {
    var value: UInt64 = 0
    let scanned = Scanner(string: hex).scanHexInt64(&value)
    precondition(
      scanned && hex.count == 6,
      "Color(hex:) expects a 6-digit hex string with no '#', got \(hex.debugDescription)")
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
      .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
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
      .font(AgnesTheme.font(size: 14, weight: .medium, relativeTo: .body))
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
