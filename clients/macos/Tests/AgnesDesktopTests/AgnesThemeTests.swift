import AppKit
import SwiftUI
import XCTest

@testable import AgnesDesktop

final class AgnesThemeTests: XCTestCase {
  /// Spec 6: "rail 240 / 56, row 34, primary #0284c7, primary-light #e0f2fe".
  func testGeometryAndPaletteMatchTheWebTokens() {
    XCTAssertEqual(AgnesTheme.railWidth, 240)
    XCTAssertEqual(AgnesTheme.railCollapsedWidth, 56)
    XCTAssertEqual(AgnesTheme.railRowHeight, 34)
    XCTAssertEqual(AgnesTheme.primaryHex, "0284c7")
    XCTAssertEqual(AgnesTheme.primaryLightHex, "e0f2fe")
  }

  /// Spec 6: kind colours map to the web's `--ds-kind-*` family; an unknown
  /// kind falls back rather than crashing or rendering nothing.
  func testEveryLibraryKindHasAColour() {
    for kind in [
      "files", "data_package", "data_app", "recipe", "memory_domain", "skill", "plugin",
      "agent_template",
    ] {
      XCTAssertNotNil(AgnesTheme.kindColorHex(for: kind), "\(kind) needs a --ds-kind-* colour")
    }
    XCTAssertEqual(
      AgnesTheme.kindColorHex(for: "something_new_the_server_added"), AgnesTheme.kindFallbackHex)
  }

  /// Fix round 1, I3: the vacuous `XCTAssertNotNil` above cannot catch a typo
  /// in any of the eight CSS-sourced hexes (review's own worked example: the
  /// switch could be reduced to `default:` alone and the old test would still
  /// pass). Pin each one explicitly, against the real
  /// `--ds-kind-* → --ds-resource-*-ink` chain in `design-tokens.css`
  /// (paper theme, lines ~360-536) — not the brief's illustrative hexes,
  /// which match no token in that file (documented in the task report).
  func testKindHexesMatchTheDesignTokensPaperTheme() {
    let expected: [String: String] = [
      "data_package": "0f5f5c",
      "files": "92590a",
      "data_app": "1f6b32",
      "recipe": "86216f",
      "memory_domain": "b0246a",
      "skill": "6d28d9",
      "plugin": "1857b8",
      "agent_template": "4338ca",
    ]
    for (kind, hex) in expected {
      XCTAssertEqual(AgnesTheme.kindColorHex(for: kind), hex, "\(kind) hex drifted")
    }
    XCTAssertEqual(Set(AgnesTheme.kindKeys), Set(expected.keys))
  }

  /// Fix round 1, I2: `kindColor(for:)` (colour) and `systemImage(forKind:)`
  /// (glyph) are the two consumers of `LibraryRow.kind` and must recognise
  /// the identical key set — the review's finding was that the colour switch
  /// knew `"files"` while the old icon switch knew `"file"`/`"artifact"`/
  /// `"collection"` instead, so a real kind lost either its colour or its
  /// glyph identity depending on which the server actually sends. Both now
  /// read `AgnesTheme.kindKeys`, so this test also protects against the two
  /// switches drifting apart again.
  func testKindColorAndIconAgreeOnEveryKnownKind() {
    for kind in AgnesTheme.kindKeys {
      XCTAssertNotEqual(
        AgnesTheme.kindColorHex(for: kind), AgnesTheme.kindFallbackHex,
        "\(kind) is a known kind and must not resolve to the neutral fallback colour")
      XCTAssertNotEqual(
        AgnesTheme.systemImage(forKind: kind), "questionmark.circle",
        "\(kind) is a known kind and must not resolve to the neutral fallback glyph")
    }
    let unknown = "something_new_the_server_added"
    XCTAssertEqual(AgnesTheme.kindColorHex(for: unknown), AgnesTheme.kindFallbackHex)
    XCTAssertEqual(AgnesTheme.systemImage(forKind: unknown), "questionmark.circle")
  }

  /// Spec 6: the web tokens are a baseline that accessibility sizing may
  /// enlarge, so every chrome font is relative to a text style rather than a
  /// fixed point size.
  func testFontsAreRelativeToATextStyle() {
    XCTAssertTrue(AgnesTheme.usesRelativeFonts)
  }

  /// Fix round 1, C1: the review found Inter is not bundled and not present
  /// on a stock Mac, so `font(...)`'s fallback branch is the one that runs
  /// for every one of this theme's call sites in practice — and the old
  /// fallback (`.system(size:weight:)`) was exactly as fixed-size as the
  /// `.font(.system(size:))` calls the migration replaced, leaving
  /// `usesRelativeFonts` true while the property it names was false at
  /// runtime. This machine has no Inter installed (confirmed by the review's
  /// `system_profiler` check and re-confirmed here), so this test exercises
  /// the actual fallback path rather than the aspirational custom-font one:
  /// per the coordinator's ruling, the fallback must equal
  /// `Font.system(style).weight(weight)` — relative on every branch, never
  /// `.system(size:weight:)`.
  func testFontFallbackIsStyleRelativeNotFixedSize() {
    XCTAssertNil(
      NSFont(name: AgnesTheme.preferredFontName, size: 13),
      "Inter must be absent on this machine for this test to exercise the fallback branch")
    for style: Font.TextStyle in [.body, .headline, .largeTitle, .caption] {
      for weight: Font.Weight in [.regular, .semibold, .bold] {
        XCTAssertEqual(
          AgnesTheme.font(size: 14, weight: weight, relativeTo: style),
          Font.system(style).weight(weight),
          "fallback for \(style)/\(weight) must be style-relative")
      }
    }
  }

  /// Fix round 1, I3: nothing previously asserted that `weight` is actually
  /// applied — the custom-font branch applies it via the `.weight(_:)`
  /// modifier and the fallback via `Font.system`'s own parameter, two
  /// different mechanisms that could silently diverge. `Font` is `Equatable`,
  /// so two different weights at the same size/style must produce visibly
  /// different `Font` values.
  func testWeightIsAppliedAndDistinguishable() {
    let regular = AgnesTheme.font(size: 14, weight: .regular, relativeTo: .body)
    let bold = AgnesTheme.font(size: 14, weight: .bold, relativeTo: .body)
    XCTAssertNotEqual(regular, bold)
  }

  /// Fix round 1, I5: `monoFont` is a dedicated sibling to `font(...)`
  /// (`Font.custom(_:size:relativeTo:)` has no `design:` parameter, so a
  /// `design:` argument on `font(...)` could only apply on one branch,
  /// reproducing C1 a second time). Its own fallback chain must also stay
  /// relative on every branch.
  func testMonoFontFallbackIsStyleRelative() {
    if NSFont(name: AgnesTheme.preferredMonoFontName, size: 12) == nil,
      NSFont(name: AgnesTheme.fallbackMonoFontName, size: 12) == nil
    {
      XCTAssertEqual(
        AgnesTheme.monoFont(size: 12, relativeTo: .footnote),
        Font.system(.footnote, design: .monospaced))
    } else {
      // At least one named mono face is installed (true for `Menlo`, which
      // ships with every macOS): the function must still return a value
      // without crashing, and different styles must resolve differently.
      XCTAssertNotEqual(
        AgnesTheme.monoFont(size: 12, relativeTo: .footnote),
        AgnesTheme.monoFont(size: 12, relativeTo: .largeTitle))
    }
  }

  /// Fix round 1, I1: the review's census found every bucket in the
  /// size→style migration was monotonic except 14 pt, which had been
  /// anchored to `.subheadline` — a style whose macOS base size sits BELOW
  /// the 13 pt `.body` anchor used for the 13 pt copy it is meant to
  /// outrank. This walks `sizeStyleTable` in ascending literal-size order
  /// and asserts the OS-measured base size for each entry's style is never
  /// smaller than the previous entry's — i.e. Dynamic Type cannot invert
  /// the hierarchy the literal sizes encode. Measured via
  /// `NSFont.preferredFont(forTextStyle:)`, not asserted from an assumed
  /// Apple HIG table.
  func testSizeStyleTableScalesMonotonically() {
    let ordered = AgnesTheme.sizeStyleTable.sorted { $0.size < $1.size }
    var previousSize: CGFloat = 0
    var previousBase: CGFloat = 0
    for entry in ordered {
      let base = AgnesTheme.referenceSize(for: entry.style)
      XCTAssertGreaterThanOrEqual(
        base, previousBase,
        "\(entry.size)pt/\(entry.style) (base \(base)) must not shrink below "
          + "\(previousSize)pt's anchor (base \(previousBase))")
      previousSize = entry.size
      previousBase = base
    }
  }

  /// Fix round 1, I3: nothing previously measured contrast, so the
  /// CSS-sourced kind palette's actual 4.5:1+ clearance (documented in the
  /// task report as 5.3-8.5:1) was a coincidence, not a guarantee — an
  /// all-grey theme with the right hex *count* would have passed every
  /// other test in this file. WCAG relative-luminance contrast, every kind
  /// colour (rendered as small text/icon-plus-label in the Library table)
  /// against both surfaces the table actually uses (`AgnesTheme.surface`
  /// white and `AgnesTheme.canvas`), held to the AA text threshold 4.5:1.
  func testKindColoursClearAATextContrastOnBothSurfaces() {
    let backgrounds: [(name: String, hex: String)] = [
      ("surface", "ffffff"),
      ("canvas", "f3f6fa"),
    ]
    for background in backgrounds {
      for kind in AgnesTheme.kindKeys {
        let hex = AgnesTheme.kindColorHex(for: kind)
        let ratio = Self.contrastRatio(hex, background.hex)
        XCTAssertGreaterThanOrEqual(
          ratio, 4.5, "\(kind) (#\(hex)) on \(background.name) (#\(background.hex)) is only \(ratio)"
        )
      }
    }
  }

  /// Fix round 1, I3/Minor 6: `primary` is used as an icon/fill accent
  /// (selected-row backgrounds, the primary button's gradient), not as
  /// small body text, so the applicable bar is WCAG 1.4.11's non-text
  /// contrast (3.0:1), not the 4.5:1 text threshold — `primary` on white
  /// measures ~4.10:1 and on canvas ~3.78:1, both below 4.5 but both above
  /// 3.0. The review recorded (Minor 6) that white-on-`primary` at 14pt
  /// semibold undershoots 4.5:1 for the button label specifically, that
  /// this is faithful to the web (`paper-skin.css`) and must not be
  /// "fixed" unilaterally, and that `actionHover`/`primaryDark` (`#0369a1`,
  /// 5.93:1) is the theme's own compliant alternative when a caller does
  /// need AA text contrast against white. This test pins the non-text bar
  /// so a real regression (a much darker `--ds-primary`) still fails.
  func testPrimaryClearsNonTextContrastOnBothSurfaces() {
    for (name, hex) in [("surface", "ffffff"), ("canvas", "f3f6fa")] {
      let ratio = Self.contrastRatio(AgnesTheme.primaryHex, hex)
      XCTAssertGreaterThanOrEqual(
        ratio, 3.0, "primary (#\(AgnesTheme.primaryHex)) on \(name) (#\(hex)) is only \(ratio)")
    }
  }

  // MARK: - WCAG contrast helper

  private static func relativeLuminance(_ hex: String) -> Double {
    var value: UInt64 = 0
    Scanner(string: hex).scanHexInt64(&value)
    let channels = [(value & 0xFF0000) >> 16, (value & 0x00FF00) >> 8, value & 0x0000FF]
    let linear = channels.map { channel -> Double in
      let c = Double(channel) / 255
      return c <= 0.03928 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
    }
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
  }

  private static func contrastRatio(_ hexA: String, _ hexB: String) -> Double {
    let a = relativeLuminance(hexA) + 0.05
    let b = relativeLuminance(hexB) + 0.05
    return a > b ? a / b : b / a
  }
}
