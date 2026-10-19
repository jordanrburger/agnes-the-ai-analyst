import AppKit
import SwiftUI
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

final class AgnesThemeTests: XCTestCase {
  func testThePackagedAppFindsItsResourcesInsideContentsResources() throws {
    let root = FileManager.default.temporaryDirectory
      .appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let packaged = try makeApp(at: root.appendingPathComponent("Agnes.app"), withOrb: true)
    let found = try XCTUnwrap(
      AgnesTheme.resourceURL(named: "AgnesOrb", withExtension: "png", in: packaged))
    XCTAssertTrue(
      found.resolvingSymlinksInPath().path.hasPrefix(
        packaged.bundleURL.resolvingSymlinksInPath().path))
    XCTAssertNotNil(NSImage(contentsOf: found))

    let empty = try makeApp(at: root.appendingPathComponent("Empty.app"), withOrb: false)
    XCTAssertNil(AgnesTheme.resourceURL(named: "AgnesOrb", withExtension: "png", in: empty))
  }

  private func makeApp(at app: URL, withOrb: Bool) throws -> Bundle {
    let contents = app.appendingPathComponent("Contents")
    let resources = contents.appendingPathComponent("Resources/AgnesDesktop_AgnesDesktop.bundle")
    try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    let plist: [String: Any] = [
      "CFBundleIdentifier": "com.agnes.desktop.\(app.deletingPathExtension().lastPathComponent)",
      "CFBundlePackageType": "APPL",
    ]
    try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
      .write(to: contents.appendingPathComponent("Info.plist"))
    if withOrb {
      let shipped = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("Sources/AgnesDesktop/Resources/AgnesOrb.png")
      try FileManager.default.copyItem(at: shipped, to: resources.appendingPathComponent("AgnesOrb.png"))
    }
    return try XCTUnwrap(Bundle(url: app))
  }

  func testGeometryAndPaletteMatchTheWebTokens() {
    XCTAssertEqual(AgnesTheme.railWidth, 240)
    XCTAssertEqual(AgnesTheme.railCollapsedWidth, 56)
    XCTAssertEqual(AgnesTheme.railRowHeight, 30)
    XCTAssertEqual(AgnesPalette.primaryHex, "0369a1")
    XCTAssertEqual(AgnesPalette.primaryLightHex, "e0f2fe")
  }

  /// Spec 6: kind colours map to the web's `--ds-kind-*` family; an unknown
  /// kind falls back rather than crashing or rendering nothing.
  func testEveryLibraryKindHasAColour() {
    for kind in [
      "files", "data_package", "data_app", "recipe", "memory_domain", "skill", "plugin",
      "agent_template",
    ] {
      XCTAssertNotNil(AgnesPalette.kindColorHex(for: kind), "\(kind) needs a --ds-kind-* colour")
    }
    XCTAssertEqual(
      AgnesPalette.kindColorHex(for: "something_new_the_server_added"), AgnesPalette.kindFallbackHex)
  }

  /// The vacuous `XCTAssertNotNil` above cannot catch a typo in any of the
  /// eight CSS-sourced hexes (for example, the switch could
  /// be reduced to `default:` alone and the old test would still pass). Pin
  /// each one explicitly, against the real `--ds-kind-* →
  /// --ds-resource-*-ink` chain in `design-tokens.css` (paper theme, lines
  /// ~360-536) — not the brief's illustrative hexes, which match no token in
  /// that file (documented in the task report).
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
      XCTAssertEqual(AgnesPalette.kindColorHex(for: kind), hex, "\(kind) hex drifted")
    }
    XCTAssertEqual(Set(AgnesPalette.kindKeys), Set(expected.keys))
  }

  /// `kindColor(for:)` (colour) and `systemImage(forKind:)` (glyph) are the
  /// two consumers of `LibraryRow.kind` and must recognise the identical key
  /// set — the colour switch used to know `"files"`
  /// while the old icon switch knew `"file"`/`"artifact"`/ `"collection"`
  /// instead, so a real kind lost either its colour or its glyph identity
  /// depending on which the server actually sends. Both now read
  /// `AgnesPalette.kindKeys`, so this test also protects against the two
  /// switches drifting apart again.
  func testKindColorAndIconAgreeOnEveryKnownKind() {
    for kind in AgnesPalette.kindKeys {
      XCTAssertNotEqual(
        AgnesPalette.kindColorHex(for: kind), AgnesPalette.kindFallbackHex,
        "\(kind) is a known kind and must not resolve to the neutral fallback colour")
      XCTAssertNotEqual(
        AgnesTheme.systemImage(forKind: kind), "questionmark.circle",
        "\(kind) is a known kind and must not resolve to the neutral fallback glyph")
    }
    let unknown = "something_new_the_server_added"
    XCTAssertEqual(AgnesPalette.kindColorHex(for: unknown), AgnesPalette.kindFallbackHex)
    XCTAssertEqual(AgnesTheme.systemImage(forKind: unknown), "questionmark.circle")
  }

  /// Nothing previously measured contrast, so the CSS-sourced kind
  /// palette's actual 4.5:1+ clearance (documented in the task report as
  /// 5.3-8.5:1) was a coincidence, not a guarantee — an all-grey theme
  /// with the right hex *count* would have passed every other test in this
  /// file. WCAG relative-luminance contrast, every kind colour (rendered
  /// as small text/icon-plus-label in the Library table) against both
  /// surfaces the table actually uses (`AgnesTheme.surface` white and
  /// `AgnesTheme.canvas`), held to the AA text threshold 4.5:1.
  func testKindColoursClearAATextContrastOnBothSurfaces() {
    let backgrounds: [(name: String, hex: String)] = [
      ("surface", "ffffff"),
      ("canvas", "f3f6fa"),
    ]
    for background in backgrounds {
      for kind in AgnesPalette.kindKeys {
        let hex = AgnesPalette.kindColorHex(for: kind)
        let ratio = Self.contrastRatio(hex, background.hex)
        XCTAssertGreaterThanOrEqual(
          ratio, 4.5, "\(kind) (#\(hex)) on \(background.name) (#\(background.hex)) is only \(ratio)"
        )
      }
    }
  }

  func testPrimaryClearsNonTextContrastOnBothSurfaces() {
    for (name, hex) in [("surface", "ffffff"), ("canvas", "f3f6fa")] {
      let ratio = Self.contrastRatio(AgnesPalette.primaryHex, hex)
      XCTAssertGreaterThanOrEqual(
        ratio, 3.0, "primary (#\(AgnesPalette.primaryHex)) on \(name) (#\(hex)) is only \(ratio)")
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
