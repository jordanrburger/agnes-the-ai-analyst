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
    guard hex.count == 6, hex.allSatisfy(\.isHexDigit), let value = UInt64(hex, radix: 16) else { return nil }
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
  public static let canvas = PaletteColor(light: "fafbfc", dark: "0c1224")
  public static let surface = PaletteColor(light: "ffffff", dark: "141a30")
  public static let surfaceMuted = PaletteColor(light: "f5f7fb", dark: "1c2440")
  public static let surfaceSunken = PaletteColor(light: "eaeef2", dark: "1a2038")
  public static let border = PaletteColor(light: "eaecf0", dark: "283255")
  public static let divider = PaletteColor(light: "f2f4f7", dark: "1f2845")
  public static let text = PaletteColor(light: "101828", dark: "f3f6ff")
  public static let textSecondary = PaletteColor(light: "475467", dark: "b9c1d8")
  public static let textMuted = PaletteColor(light: "5d6679", dark: "939bb6")
  public static let textDisabled = PaletteColor(light: "94a3b8", dark: "4a5168")

  public static let primaryHex = "2b4292"
  public static let primaryLightHex = "eff3ff"

  public static let action = PaletteColor(light: primaryHex, dark: "4ec096")
  public static let actionHover = PaletteColor(light: "1c2f79", dark: "38af80")
  public static let actionFill = PaletteColor(light: primaryHex, dark: "4ec096")
  public static let actionFillHover = PaletteColor(light: "1c2f79", dark: "38af80")
  public static let actionInk = PaletteColor(light: "ffffff", dark: "0c1224")
  public static let actionTint = PaletteColor(
    light: primaryLightHex, dark: "4ec096", darkOpacity: 0.16)
  public static let selectedInk = PaletteColor(light: "1c2f79", dark: "38af80")

  public static let assistant = PaletteColor(light: "2b4292", dark: "0284c7")
  public static let assistantHover = PaletteColor(light: "1c2f79", dark: "0369a1")
  public static let assistantSoft = PaletteColor(light: "eff3ff", dark: "1a3450")
  public static let assistantLine = PaletteColor(light: "c6d4f6", dark: "22587c")
  public static let assistantInk = PaletteColor(light: "1c2f79", dark: "7dd3fc")
  public static let userBubble = PaletteColor(light: "f5f7fb", dark: "1c2440")

  public static let successBackground = PaletteColor(
    light: "e6f6f4", dark: "16a34a", darkOpacity: 0.2)
  public static let successInk = PaletteColor(light: "0f766e", dark: "86e1a3")
  public static let warnBackground = PaletteColor(
    light: "fff7e8", dark: "f5c84b", darkOpacity: 0.18)
  public static let warnInk = PaletteColor(light: "b45309", dark: "ffd970")
  public static let warnIcon = PaletteColor(light: "d47206", dark: "f5c84b")
  public static let dangerBackground = PaletteColor(
    light: "feecec", dark: "dc2626", darkOpacity: 0.22)
  public static let dangerInk = PaletteColor(light: "d12222", dark: "ff9b9b")
  public static let infoBackground = PaletteColor(
    light: "f0f9ff", dark: "4f7cf2", darkOpacity: 0.18)
  public static let infoInk = PaletteColor(light: "075985", dark: "a8c1ff")

  public static let agentTileBackground = PaletteColor(light: "eff3ff", dark: "1c274c")
  public static let agentTileInk = PaletteColor(light: "344da5", dark: "bdcdf6")

  public static let kindPageSoft = PaletteColor(light: "eef7ff", dark: "153456")
  public static let kindPageMark = PaletteColor(light: "108edd", dark: "b6ddfe")
  public static let kindAppSoft = PaletteColor(light: "e8fbf3", dark: "163f47")
  public static let kindAppMark = PaletteColor(light: "16b38a", dark: "ace7cf")

  public static let kindKeys = [
    "data_package", "files", "data_app", "recipe", "memory_domain", "skill", "plugin",
    "agent_template",
  ]
  public static let kindFallbackHex = "475467"

  public static func kindColorHex(for kind: String) -> String {
    switch kind {
    case "data_package": "06808e"
    case "files": "b66005"
    case "data_app": "098464"
    case "recipe": "007ac1"
    case "memory_domain": "8f55bb"
    case "skill": "7260cc"
    case "plugin": "3e6fd1"
    case "agent_template": "2b4292"
    default: kindFallbackHex
    }
  }
}
