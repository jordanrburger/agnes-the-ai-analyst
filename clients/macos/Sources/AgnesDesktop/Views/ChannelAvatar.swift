import SwiftUI

struct ChannelAvatar: View {
  let name: String
  var isAgent = false
  var size: CGFloat = 22

  static func initials(_ name: String) -> String {
    let words = name.split(whereSeparator: \.isWhitespace)
    guard let first = words.first else { return "?" }
    if words.count == 1 { return String(first.prefix(2)).uppercased() }
    let last = words[words.count - 1]
    return (String(first.prefix(1)) + String(last.prefix(1))).uppercased()
  }

  var body: some View {
    ZStack {
      Circle().fill(isAgent ? AgnesTheme.assistantSoft : AgnesTheme.border)
      if isAgent {
        Image(systemName: "cpu")
          .font(AgnesTheme.font(size: size * 0.5, weight: .medium))
          .foregroundStyle(AgnesTheme.assistant)
      } else {
        Text(Self.initials(name))
          .font(AgnesTheme.font(size: size * 0.42, weight: .semibold))
          .foregroundStyle(AgnesTheme.textSecondary)
      }
    }
    .frame(width: size, height: size)
    .accessibilityHidden(true)
  }
}
