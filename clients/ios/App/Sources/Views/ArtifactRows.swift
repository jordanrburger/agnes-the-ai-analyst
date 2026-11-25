import AgnesCore
import SwiftUI

struct ArtifactRowView: View {
  @Environment(\.dynamicTypeSize) private var typeSize
  let row: ArtifactSummary
  let loader: CoverLoader?
  let searching: Bool
  var copy: OfflineCopy?
  var activity: OfflineActivity?
  var space: OfflineSpaceSave?

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      if !typeSize.isAccessibilitySize {
        CoverTile(loader: loader, coverURL: row.coverURL, kind: row.isSpace ? .space : .page)
      }
      VStack(alignment: .leading, spacing: 3) {
        Text(row.title)
          .font(.subheadline.weight(.semibold))
          .foregroundStyle(Paper.text)
          .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
        if searching, let section = row.section, !sectionTitle(section).isEmpty {
          Text(PhoneText.inSection(sectionTitle(section)))
            .font(.footnote.weight(.medium))
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(typeSize.isAccessibilitySize ? 3 : 1)
        }
        if searching, let snippet = row.snippet {
          Text(Self.attributed(snippet))
            .font(.footnote)
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(typeSize.isAccessibilitySize ? 6 : 3)
        }
        Text(
          metaLine([
            row.isSpace ? PhoneText.space : nil, row.isFinal ? PhoneText.statusFinal : nil,
            row.isSpace ? row.memberCount.map(PhoneText.artifactCount) : nil, row.ownerName,
            RelativeStamp.text(row.updatedAt),
          ])
        )
        .font(.footnote)
        .foregroundStyle(Paper.textMuted)
        .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
        if !row.labels.isEmpty {
          Label(row.labels.joined(separator: ", "), systemImage: "tag")
            .labelStyle(TightLabel())
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
            .lineLimit(1)
        }
        OfflineRowNote(activity: activity)
        OfflineSpaceNote(space: space)
        if let copy, typeSize.isAccessibilitySize { OfflineMark(copy: copy) }
      }
      Spacer(minLength: 0)
      if let copy, !typeSize.isAccessibilitySize { OfflineMark(copy: copy) }
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }

  private func sectionTitle(_ section: SearchSection) -> String {
    metaLine([section.pageTitle, section.heading.isEmpty ? nil : section.heading])
  }

  static func attributed(_ snippet: String) -> AttributedString {
    var out = AttributedString()
    for run in SearchSnippet.runs(snippet) {
      var part = AttributedString(run.text)
      if run.marked {
        part.inlinePresentationIntent = .stronglyEmphasized
        part.foregroundColor = Paper.text
      }
      out += part
    }
    return out
  }
}

struct TightLabel: LabelStyle {
  func makeBody(configuration: Configuration) -> some View {
    HStack(alignment: .firstTextBaseline, spacing: 4) {
      configuration.icon.accessibilityHidden(true)
      configuration.title
    }
  }
}

struct RecentRowView: View {
  @Environment(\.dynamicTypeSize) private var typeSize
  let entry: RecentEntry
  let loader: CoverLoader?
  var brief = false
  var copy: OfflineCopy?
  var activity: OfflineActivity?
  var space: OfflineSpaceSave?

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      if !typeSize.isAccessibilitySize {
        CoverTile(loader: loader, coverURL: entry.coverURL, kind: entry.isSpace ? .space : .page)
      }
      VStack(alignment: .leading, spacing: 3) {
        Text(entry.title)
          .font(.subheadline.weight(.semibold))
          .foregroundStyle(Paper.text)
          .lineLimit(typeSize.isAccessibilitySize ? nil : brief ? 1 : 2)
        if !brief || !entry.changed || typeSize.isAccessibilitySize {
          Text(entry.meta)
            .font(.footnote)
            .foregroundStyle(Paper.textMuted)
            .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
        }
        if entry.changed {
          Label(PhoneText.updatedSinceOpened, systemImage: "circle.fill")
            .labelStyle(TightLabel())
            .imageScale(.small)
            .font(.footnote.weight(.medium))
            .foregroundStyle(Paper.action)
        }
        OfflineRowNote(activity: activity)
        OfflineSpaceNote(space: space)
        if let copy, typeSize.isAccessibilitySize { OfflineMark(copy: copy) }
      }
      Spacer(minLength: 0)
      if let copy, !typeSize.isAccessibilitySize { OfflineMark(copy: copy) }
    }
    .padding(.vertical, brief ? 0 : 4)
    .accessibilityElement(children: .combine)
  }
}

extension RecentEntry {
  var meta: String {
    metaLine([
      isSpace ? PhoneText.space : nil, RelativeStamp.text(date: openedAt).map(PhoneText.opened),
      isFinal ? PhoneText.statusFinal : nil, ownerName,
    ])
  }
}

struct HomeHeader: View {
  let title: String
  let action: String
  let label: String
  let perform: () -> Void

  var body: some View {
    ViewThatFits(in: .horizontal) {
      HStack { content }
      VStack(alignment: .leading, spacing: 0) { content }
    }
    .textCase(nil)
  }

  @ViewBuilder
  private var content: some View {
    Text(title)
      .font(.headline)
      .foregroundStyle(Paper.text)
      .accessibilityAddTraits(.isHeader)
      .frame(maxWidth: .infinity, alignment: .leading)
    Button(action: perform) {
      HStack(spacing: 4) {
        Text(action)
        Image(systemName: "chevron.forward").font(.caption.weight(.semibold)).accessibilityHidden(true)
      }
      .font(.subheadline)
      .frame(minWidth: 44, minHeight: 44, alignment: .trailing)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .foregroundStyle(Paper.action)
    .accessibilityLabel(label)
  }
}

struct ListNote: View {
  let text: String
  var actionTitle: String?
  var action: (() -> Void)?

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(text)
        .font(.footnote)
        .foregroundStyle(Paper.infoInk)
        .fixedSize(horizontal: false, vertical: true)
      if let actionTitle, let action {
        Button(actionTitle, action: action)
          .font(.footnote.weight(.semibold))
          .buttonStyle(.bordered)
          .tint(Paper.action)
      }
    }
    .listRowBackground(Paper.infoBackground)
  }
}
