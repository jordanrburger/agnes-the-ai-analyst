import Foundation

public struct RGBColor: Equatable, Sendable {
  public let red: Double
  public let green: Double
  public let blue: Double

  public init(red: Double, green: Double, blue: Double) {
    self.red = red
    self.green = green
    self.blue = blue
  }

  public init?(hex: String) {
    var value: UInt64 = 0
    guard hex.count == 6, Scanner(string: hex).scanHexInt64(&value) else { return nil }
    self.init(
      red: Double((value & 0xFF0000) >> 16) / 255,
      green: Double((value & 0x00FF00) >> 8) / 255,
      blue: Double(value & 0x0000FF) / 255)
  }
}

public struct PaletteColor: Equatable, Sendable {
  public let light: String
  public let dark: String
  public let darkOpacity: Double

  public init(light: String, dark: String, darkOpacity: Double = 1) {
    self.light = light
    self.dark = dark
    self.darkOpacity = darkOpacity
  }

  public var lightRGB: RGBColor? { RGBColor(hex: light) }
  public var darkRGB: RGBColor? { RGBColor(hex: dark) }
}

public enum AgnesPalette {
  public static let canvas = PaletteColor(light: "f3f6fa", dark: "0c1224")
  public static let surface = PaletteColor(light: "ffffff", dark: "141a30")
  public static let surfaceMuted = PaletteColor(light: "f5f7fb", dark: "1c2440")
  public static let surfaceSunken = PaletteColor(light: "eaeef2", dark: "1a2038")
  public static let border = PaletteColor(light: "e2e8f0", dark: "283255")
  public static let divider = PaletteColor(light: "edf2f8", dark: "1f2845")
  public static let text = PaletteColor(light: "0f172a", dark: "f3f6ff")
  public static let textSecondary = PaletteColor(light: "475569", dark: "b9c1d8")
  public static let textMuted = PaletteColor(light: "5c6b80", dark: "939bb6")
  public static let textDisabled = PaletteColor(light: "94a3b8", dark: "4a5168")

  public static let primaryHex = "0369a1"
  public static let primaryLightHex = "e0f2fe"

  public static let action = PaletteColor(light: primaryHex, dark: "7dd3fc")
  public static let actionHover = PaletteColor(light: "075985", dark: "bae6fd")
  public static let actionFill = PaletteColor(light: primaryHex, dark: "38bdf8")
  public static let actionFillHover = PaletteColor(light: "075985", dark: "7dd3fc")
  public static let actionInk = PaletteColor(light: "ffffff", dark: "0c1224")
  public static let actionTint = PaletteColor(
    light: primaryLightHex, dark: "38bdf8", darkOpacity: 0.16)
  public static let selectedInk = PaletteColor(light: "075985", dark: "7dd3fc")

  public static let assistant = PaletteColor(light: "0284c7", dark: "38bdf8")
  public static let assistantHover = PaletteColor(light: "0369a1", dark: "7dd3fc")
  public static let assistantSoft = PaletteColor(
    light: "e0f2fe", dark: "38bdf8", darkOpacity: 0.16)
  public static let assistantLine = PaletteColor(
    light: "bae6fd", dark: "38bdf8", darkOpacity: 0.4)
  public static let userBubble = PaletteColor(light: "f0f9ff", dark: "1c2440")

  public static let successBackground = PaletteColor(
    light: "e6f6f4", dark: "86e1a3", darkOpacity: 0.14)
  public static let successInk = PaletteColor(light: "0f766e", dark: "86e1a3")
  public static let warnBackground = PaletteColor(
    light: "fff7e8", dark: "ffd970", darkOpacity: 0.14)
  public static let warnInk = PaletteColor(light: "b45309", dark: "ffd970")
  public static let warnIcon = PaletteColor(light: "d47206", dark: "ffd970")
  public static let dangerBackground = PaletteColor(
    light: "feecec", dark: "ff9b9b", darkOpacity: 0.14)
  public static let dangerInk = PaletteColor(light: "d12222", dark: "ff9b9b")
  public static let infoBackground = PaletteColor(
    light: "f0f9ff", dark: "7dd3fc", darkOpacity: 0.14)
  public static let infoInk = PaletteColor(light: "075985", dark: "7dd3fc")

  public static let agentTileBackground = PaletteColor(
    light: "ecfdf5", dark: "10b981", darkOpacity: 0.16)
  public static let agentTileInk = PaletteColor(light: "047857", dark: "6ee7b7")

  public static let kindKeys = [
    "data_package", "files", "data_app", "recipe", "memory_domain", "skill", "plugin",
    "agent_template",
  ]
  public static let kindFallbackHex = "64748b"

  public static func kindColorHex(for kind: String) -> String {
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
}
