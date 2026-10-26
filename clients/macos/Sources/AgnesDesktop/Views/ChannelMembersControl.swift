import AgnesCore
import SwiftUI

struct ChannelMembersControl: View {
  @ObservedObject var model: ChannelModel
  let webUrl: String?

  @State private var isPresented = false
  @State private var filter = ""

  private static let stackLimit = 4
  private static let filterThreshold = 6

  private var people: [ChannelMember] {
    let viewer = model.channel?.viewerUserID
    return model.members.filter { $0.userID == viewer } + model.members.filter { $0.userID != viewer }
  }

  private func label(_ member: ChannelMember) -> String {
    member.userID == model.channel?.viewerUserID ? Vocabulary.channelsYou : member.displayName
  }

  var body: some View {
    if let channel = model.channel, !model.members.isEmpty {
      Button {
        isPresented.toggle()
      } label: {
        HStack(spacing: 6) {
          HStack(spacing: -5) {
            if channel.agentSlug?.isEmpty == false {
              stacked(ChannelAvatar(name: channel.displayAgentName, isAgent: true, size: 24))
            }
            ForEach(people.prefix(Self.stackLimit)) { member in
              stacked(ChannelAvatar(name: member.displayName, size: 24))
            }
          }
          if people.count > Self.stackLimit {
            Text(Vocabulary.channelsMembersOverflow(count: people.count - Self.stackLimit))
              .font(AgnesTheme.font(size: 11, weight: .semibold))
              .foregroundStyle(AgnesTheme.textSecondary)
          }
          Text(people.count <= 1 ? Vocabulary.channelsOnlyYou : Vocabulary.channelsPeopleCount(count: people.count))
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textMuted)
        }
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      .help(Vocabulary.channelsMembersTitle)
      .accessibilityLabel(
        Vocabulary.channelsMembersAccessibility(names: people.map(label).joined(separator: ", ")))
      .popover(isPresented: $isPresented, arrowEdge: .bottom) {
        popover(channel)
      }
      .onChange(of: model.channelID) { _, _ in
        isPresented = false
        filter = ""
      }
    }
  }

  private func stacked(_ avatar: ChannelAvatar) -> some View {
    avatar.overlay(Circle().stroke(AgnesTheme.canvas, lineWidth: 2))
  }

  private func matches(_ texts: [String?]) -> Bool {
    let terms = ChannelMention.fold(filter).split(whereSeparator: \.isWhitespace)
    guard !terms.isEmpty else { return true }
    let haystack = ChannelMention.fold(texts.compactMap { $0 }.joined(separator: " "))
    return terms.allSatisfy { haystack.contains($0) }
  }

  private func popover(_ channel: ChannelDetail) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.channelsMembersTitle).agnesSectionLabel()
      if people.count > Self.filterThreshold {
        TextField(Vocabulary.channelsFilterPeople, text: $filter)
          .textFieldStyle(.roundedBorder)
      }
      ScrollView {
        VStack(alignment: .leading, spacing: 6) {
          if let slug = channel.agentSlug, !slug.isEmpty,
            matches([channel.displayAgentName, slug, Vocabulary.channelsKindAgent])
          {
            row(
              avatar: ChannelAvatar(name: channel.displayAgentName, isAgent: true, size: 26),
              title: channel.displayAgentName, detail: "@" + slug, kind: Vocabulary.channelsKindAgent)
          }
          ForEach(people.filter { matches([label($0), $0.displayName, $0.email, $0.role]) }) { member in
            let isViewer = member.userID == channel.viewerUserID
            row(
              avatar: ChannelAvatar(name: member.displayName, size: 26),
              title: isViewer ? Vocabulary.channelsYouNamed(name: member.displayName) : member.displayName,
              detail: [member.email, member.role].compactMap { $0 }.joined(separator: " · "),
              kind: nil)
          }
        }
      }
      .frame(maxHeight: 320)
      Divider().overlay(AgnesTheme.divider)
      Button {
        isPresented = false
        let encoded = channel.id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? channel.id
        WebLinkOpener.open(webUrl: webUrl, path: Vocabulary.Path.channels + "/" + encoded + "/settings")
      } label: {
        HStack(spacing: 4) {
          Text(Vocabulary.channelsManageMembers)
          Image(systemName: "arrow.up.right").font(AgnesTheme.font(size: 10, weight: .semibold))
        }
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.action)
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      .help(Vocabulary.opensInYourBrowser)
    }
    .padding(14)
    .frame(width: 300)
  }

  private func row(avatar: ChannelAvatar, title: String, detail: String, kind: String?) -> some View {
    HStack(spacing: 8) {
      avatar
      VStack(alignment: .leading, spacing: 1) {
        Text(title)
          .font(AgnesTheme.font(size: 13, weight: .medium))
          .foregroundStyle(AgnesTheme.text)
          .lineLimit(1)
        if !detail.isEmpty {
          Text(detail)
            .font(AgnesTheme.font(size: 11.5))
            .foregroundStyle(AgnesTheme.textMuted)
            .lineLimit(1)
            .truncationMode(.middle)
        }
      }
      Spacer(minLength: 0)
      if let kind {
        Text(kind)
          .font(AgnesTheme.font(size: 11))
          .foregroundStyle(AgnesTheme.textMuted)
      }
    }
    .accessibilityElement(children: .combine)
  }
}
