import AgnesCore
import SwiftUI

struct TimestampText: View {
  let iso: String

  var body: some View {
    let shown = ConversationTimeFormatting.timestamp(from: iso) ?? iso
    Text(shown)
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.textMuted)
      .help(ConversationTimeFormatting.exactTooltip(from: iso) ?? iso)
  }
}
