import AgnesCore
import SwiftUI

struct ChannelRailSection: View {
  @ObservedObject var model: ChannelsModel
  @ObservedObject var channel: ChannelModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  var body: some View {
    if model.railPhase != .hidden {
      VStack(alignment: .leading, spacing: 2) {
        header
        content
      }
    }
  }

  private var header: some View {
    HStack(alignment: .firstTextBaseline) {
      Text(Vocabulary.railChannelsHeading).agnesSectionLabel()
      Spacer(minLength: 0)
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.channelsNew)
      } label: {
        HStack(spacing: 3) {
          Text(Vocabulary.railNewChannel)
          Image(systemName: "arrow.up.right")
            .font(AgnesTheme.font(size: 9, weight: .semibold))
        }
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      .help(Vocabulary.opensInYourBrowser)
      .accessibilityHint(Vocabulary.opensInYourBrowser)
    }
    .padding(.horizontal, AgnesTheme.compactSpacing)
    .padding(.top, AgnesTheme.spacing)
    .padding(.bottom, 4)
  }

  @ViewBuilder
  private var content: some View {
    switch model.railPhase {
    case .loading:
      RailSkeletonRows(showsDetailLine: true)
    case .failed:
      note(Vocabulary.railChannelsError).help(model.errorMessage ?? "")
    case .rows, .hidden:
      ForEach(model.rows) { row in
        channelRow(row)
      }
    }
  }

  private func note(_ text: String) -> some View {
    Text(text)
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.textMuted)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .fixedSize(horizontal: false, vertical: true)
  }

  private func channelRow(_ row: ChannelRailRow) -> some View {
    let selected = app.selectedDestination == .channel && channel.channelID == row.id
    return Button {
      app.selectedDestination = .channel
      Task { await channel.open(channelID: row.id, executable: app.executableURL) }
    } label: {
      HStack(alignment: .center, spacing: 8) {
        Image(systemName: "number")
          .font(AgnesTheme.font(size: 12, weight: .medium))
          .foregroundStyle(AgnesTheme.textMuted)
          .frame(width: 16)
        VStack(alignment: .leading, spacing: 0) {
          Text(row.name)
            .font(selected || row.isUnread ? AgnesTheme.railRowSelectedFont : AgnesTheme.railRowFont)
            .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.text)
            .lineLimit(1)
          Text(Vocabulary.railChannelWithAgent(agent: row.agentName))
            .font(AgnesTheme.font(size: 11.5))
            .foregroundStyle(AgnesTheme.textMuted)
            .lineLimit(1)
        }
        Spacer(minLength: 0)
        if row.sealed || row.blocked {
          Text(row.sealed ? Vocabulary.railChannelHidden : Vocabulary.railChannelPaused)
            .font(AgnesTheme.font(size: 11))
            .foregroundStyle(AgnesTheme.warnInk)
        }
        if row.mentioned {
          Image(systemName: "at")
            .font(AgnesTheme.font(size: 10, weight: .bold))
            .foregroundStyle(AgnesTheme.actionInk)
            .frame(width: 16, height: 16)
            .background(AgnesTheme.actionFill, in: Circle())
            .accessibilityHidden(true)
        } else if row.unread > 0 {
          UnreadDot()
        }
      }
      .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.vertical, 2)
      .contentShape(Rectangle())
      .accessibilityElement(children: .ignore)
      .accessibilityLabel(accessibilityLabel(row))
      .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
  }

  private func accessibilityLabel(_ row: ChannelRailRow) -> String {
    if row.sealed { return Vocabulary.railChannelHistoryHidden(name: row.name) }
    var parts = [row.name, Vocabulary.railChannelWithAgent(agent: row.agentName)]
    if row.blocked { parts.append(Vocabulary.railChannelAgentPaused) }
    if row.mentioned {
      parts.append(Vocabulary.railChannelMentioned)
    } else if row.unread > 0 {
      parts.append(Vocabulary.railChannelUnread)
    }
    return parts.joined(separator: ", ")
  }
}
