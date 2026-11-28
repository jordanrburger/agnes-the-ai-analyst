import AgnesCore
import SwiftUI
import UIKit

final class ParsedMarkdownCache: @unchecked Sendable {
  static let shared = ParsedMarkdownCache()

  private final class Entry {
    let blocks: [AgentMarkdownBlock]
    init(_ blocks: [AgentMarkdownBlock]) { self.blocks = blocks }
  }

  private let cache: NSCache<NSString, Entry> = {
    let cache = NSCache<NSString, Entry>()
    cache.countLimit = 300
    return cache
  }()

  func blocks(_ text: String, rich: Bool) -> [AgentMarkdownBlock] {
    let key = ((rich ? "r:" : "p:") + text) as NSString
    if let entry = cache.object(forKey: key) { return entry.blocks }
    let blocks = AgentMarkdownParser.parse(text, rich: rich)
    cache.setObject(Entry(blocks), forKey: key)
    return blocks
  }
}

struct MarkdownBlocksView: View {
  private let blocks: [AgentMarkdownBlock]
  private let answer: Bool

  init(text: String, streaming: Bool = false, answer: Bool = false) {
    let source = answer ? AnswerText.prepared(text, streaming: streaming) : text
    blocks = ParsedMarkdownCache.shared.blocks(source, rich: answer)
    self.answer = answer
  }

  init(blocks: [AgentMarkdownBlock]) {
    self.blocks = blocks
    answer = false
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
        if answer, block.usesColumnWidth {
          MarkdownBlockView(block: block).columnWidth()
        } else if answer {
          MarkdownBlockView(block: block).readableWidth()
        } else {
          MarkdownBlockView(block: block)
        }
      }
    }
    .foregroundStyle(Paper.text)
    .textSelection(.enabled)
  }
}

extension AgentMarkdownBlock {
  fileprivate var usesColumnWidth: Bool {
    switch self {
    case .code, .table, .svg, .image: true
    default: false
    }
  }
}

struct MarkdownBlockView: View {
  let block: AgentMarkdownBlock

  var body: some View {
    switch block {
    case .heading(let level, let text):
      InlineText(source: text)
        .font(level <= 1 ? .title2.bold() : level == 2 ? .title3.bold() : .headline)
        .accessibilityAddTraits(.isHeader)
    case .paragraph(let text):
      InlineText(source: text)
        .fixedSize(horizontal: false, vertical: true)
    case .list(let ordered, let items):
      VStack(alignment: .leading, spacing: 4) {
        ForEach(Array(items.enumerated()), id: \.offset) { index, item in
          ListItemView(item: item, marker: marker(ordered: ordered, item: item, index: index))
        }
      }
    case .quote(let text):
      QuoteFrame {
        InlineText(source: text)
          .foregroundStyle(Paper.textSecondary)
          .fixedSize(horizontal: false, vertical: true)
      }
    case .quoteBlocks(let inner):
      QuoteFrame {
        AnyView(MarkdownBlocksView(blocks: inner).foregroundStyle(Paper.textSecondary))
      }
    case .code(let language, let content):
      FencedCodeView(language: language, content: content)
    case .table(let headers, let rows):
      ScrollView(.horizontal, showsIndicators: false) {
        Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
          GridRow {
            ForEach(Array(headers.enumerated()), id: \.offset) { _, header in
              InlineText(source: header).bold()
            }
          }
          Divider()
          ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
            GridRow {
              ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                InlineText(source: cell)
              }
            }
          }
        }
        .font(.footnote)
        .padding(10)
      }
      .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
    case .divider:
      Divider()
    case .svg(let source):
      SvgBlock(source: source, copyText: source, label: ChatText.picture)
    case .image(let alt, let source, let link):
      MarkdownImageView(alt: alt, source: source, link: link)
    }
  }

  private func marker(ordered: Bool, item: AgentMarkdownListItem, index: Int) -> String {
    if let ordinal = item.ordinal { return "\(ordinal)." }
    return ordered && item.level == 0 ? "\(index + 1)." : "•"
  }
}

struct FencedCodeView: View {
  let language: String?
  let content: String

  var body: some View {
    let name = AgentMarkdownParser.fenceLanguage(language)
    if name == "mermaid" {
      MermaidView(code: content)
    } else if let name, AnswerChartSpec.languages.contains(name), let spec = AnswerChartSpec.parse(content) {
      AnswerChartView(spec: spec)
    } else {
      CodeBlockView(language: language, content: content)
    }
  }
}

struct QuoteFrame<Content: View>: View {
  @ViewBuilder let content: Content

  var body: some View {
    HStack(alignment: .top, spacing: 8) {
      RoundedRectangle(cornerRadius: 1.5)
        .fill(Paper.assistant)
        .frame(width: 3)
      content
    }
  }
}

struct ListItemView: View {
  let item: AgentMarkdownListItem
  let marker: String

  var body: some View {
    HStack(alignment: .firstTextBaseline, spacing: 6) {
      if let checked = item.checked {
        Image(systemName: checked ? "checkmark.square.fill" : "square")
          .foregroundStyle(checked ? Paper.action : Paper.textMuted)
          .accessibilityLabel(checked ? ChatText.taskDone : ChatText.taskOpen)
      } else {
        Text(marker)
          .foregroundStyle(Paper.textSecondary)
          .accessibilityHidden(true)
      }
      VStack(alignment: .leading, spacing: 6) {
        InlineText(source: item.text)
          .strikethrough(item.checked == true, color: Paper.textMuted)
          .foregroundStyle(item.checked == true ? Paper.textSecondary : Paper.text)
          .fixedSize(horizontal: false, vertical: true)
        if !item.children.isEmpty {
          AnyView(MarkdownBlocksView(blocks: item.children))
        }
      }
    }
    .padding(.leading, CGFloat(item.level) * 16)
  }
}

struct InlineText: View {
  let source: String

  var body: some View {
    ChatInlineIcons.segments(source).reduce(Text(verbatim: "")) { text, segment in
      switch segment {
      case .text(let part):
        Text("\(text)\(Text(AgentInlineMarkdown.attributedString(for: part)))")
      case .icon(let symbol):
        Text("\(text)\(Text(Image(systemName: symbol)).foregroundColor(Paper.action))")
      }
    }
  }
}

@MainActor
final class MessageImageCache {
  static let shared = MessageImageCache()
  private let cache: NSCache<NSString, UIImage> = {
    let cache = NSCache<NSString, UIImage>()
    cache.countLimit = 100
    cache.totalCostLimit = 64 * 1024 * 1024
    return cache
  }()
  private var failed: Set<String> = []
  private var identity: String?
  private var generation = 0

  func reset() {
    cache.removeAllObjects()
    failed.removeAll()
    identity = nil
    generation += 1
  }

  private func adopt(_ api: AgnesAPI) {
    let current = api.credentialIdentity
    guard identity != current else { return }
    reset()
    identity = current
  }

  func cached(_ raw: String, api: AgnesAPI) -> UIImage? {
    adopt(api)
    return cache.object(forKey: raw as NSString)
  }

  func load(_ raw: String, api: AgnesAPI) async -> UIImage? {
    if let image = cached(raw, api: api) { return image }
    guard !failed.contains(raw), api.isOnInstance(raw) else { return nil }
    let started = generation
    let data = try? await api.chatImageData(raw)
    guard started == generation, identity == api.credentialIdentity else { return nil }
    guard let data, let image = UIImage(data: data) else {
      if !Task.isCancelled { failed.insert(raw) }
      return nil
    }
    cache.setObject(image, forKey: raw as NSString, cost: data.count)
    return image
  }
}

struct MarkdownImageView: View {
  let alt: String
  let source: String
  let link: String?
  @Environment(\.chat) private var chat
  @Environment(\.openURL) private var openURL

  var body: some View {
    if let url = MarkdownImageView.destination(link, origin: chat.api?.origin) {
      Button {
        openURL(url)
      } label: {
        ImageContent(alt: alt, source: source, api: chat.api, linked: true)
      }
      .buttonStyle(.plain)
      .accessibilityAddTraits(.isLink)
    } else {
      ImageContent(alt: alt, source: source, api: chat.api, linked: false)
    }
  }
}

extension MarkdownImageView {
  static func destination(_ link: String?, origin: URL?) -> URL? {
    guard let link, !link.isEmpty, let url = URL(string: link, relativeTo: origin)?.absoluteURL,
      let scheme = url.scheme?.lowercased(), scheme == "https" || scheme == "http", url.host != nil
    else { return nil }
    return url
  }
}

struct ImageContent: View {
  let alt: String
  let source: String
  let api: AgnesAPI?
  let linked: Bool
  @State private var image: UIImage?
  @State private var failed = false

  var body: some View {
    if let api, api.isOnInstance(source) {
      Group {
        if let image {
          Image(uiImage: image)
            .resizable()
            .scaledToFit()
            .frame(maxWidth: image.size.width)
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .accessibilityLabel(alt.isEmpty ? ChatText.picture : alt)
        } else if failed {
          Label(alt.isEmpty ? ChatText.imageUnavailable : alt, systemImage: "photo")
            .font(.footnote)
            .foregroundStyle(Paper.textMuted)
        } else {
          ProgressView()
            .frame(maxWidth: .infinity, minHeight: 80)
        }
      }
      .task(id: source) {
        if let cached = MessageImageCache.shared.cached(source, api: api) {
          image = cached
          return
        }
        let loaded = await MessageImageCache.shared.load(source, api: api)
        guard !Task.isCancelled else { return }
        image = loaded
        failed = loaded == nil
      }
    } else if !linked, let url = URL(string: source), let scheme = url.scheme?.lowercased(),
      scheme == "https" || scheme == "http"
    {
      Link(alt.isEmpty ? source : alt, destination: url)
        .font(.body)
    } else {
      Text(alt.isEmpty ? source : alt)
    }
  }
}
