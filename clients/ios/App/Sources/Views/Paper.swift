import AgnesCore
import SwiftUI
import UIKit

extension Color {
  init(_ palette: PaletteColor) {
    self.init(
      uiColor: UIColor { traits in
        let dark = traits.userInterfaceStyle == .dark
        let rgb = (dark ? palette.darkRGB : palette.lightRGB) ?? RGBColor(red: 0.5, green: 0.5, blue: 0.5)
        return UIColor(
          red: rgb.red, green: rgb.green, blue: rgb.blue, alpha: dark ? palette.darkOpacity : 1)
      })
  }
}

enum Paper {
  static let canvas = Color(AgnesPalette.canvas)
  static let surface = Color(AgnesPalette.surface)
  static let surfaceMuted = Color(AgnesPalette.surfaceMuted)
  static let surfaceSunken = Color(AgnesPalette.surfaceSunken)
  static let divider = Color(AgnesPalette.divider)
  static let border = Color(AgnesPalette.border)
  static let text = Color(AgnesPalette.text)
  static let textSecondary = Color(AgnesPalette.textSecondary)
  static let textMuted = Color(AgnesPalette.textMuted)
  static let textDisabled = Color(AgnesPalette.textDisabled)
  static let action = Color(AgnesPalette.action)
  static let actionFill = Color(AgnesPalette.actionFill)
  static let actionInk = Color(AgnesPalette.actionInk)
  static let actionTint = Color(AgnesPalette.actionTint)
  static let assistant = Color(AgnesPalette.assistant)
  static let assistantSoft = Color(AgnesPalette.assistantSoft)
  static let userBubble = Color(AgnesPalette.userBubble)
  static let warnBackground = Color(AgnesPalette.warnBackground)
  static let warnInk = Color(AgnesPalette.warnInk)
  static let dangerBackground = Color(AgnesPalette.dangerBackground)
  static let dangerInk = Color(AgnesPalette.dangerInk)
  static let infoBackground = Color(AgnesPalette.infoBackground)
  static let infoInk = Color(AgnesPalette.infoInk)
  static let successInk = Color(AgnesPalette.successInk)
  static let agentTileBackground = Color(AgnesPalette.agentTileBackground)
  static let agentTileInk = Color(AgnesPalette.agentTileInk)
  static let kindPageSoft = Color(AgnesPalette.kindPageSoft)
  static let kindPageMark = Color(AgnesPalette.kindPageMark)
  static let kindAppSoft = Color(AgnesPalette.kindAppSoft)
  static let kindAppMark = Color(AgnesPalette.kindAppMark)
}
