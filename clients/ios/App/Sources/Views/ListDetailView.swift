import SwiftUI
import UIKit

enum ScreenRoute: Hashable, Sendable {
  case agent(AgentRoute)
  case artifact(ArtifactRoute)

  var agentSlug: String? {
    if case .agent(let route) = self { return route.slug }
    return nil
  }

  var artifactID: String? {
    if case .artifact(let route) = self { return route.id }
    return nil
  }
}

struct ColumnSplit: Equatable {
  var vertical = false
  var listLength: CGFloat
  var gap: CGFloat

  static let maxListWidth: CGFloat = 320

  static func make(size: CGSize, divisions: [CGRect]) -> ColumnSplit {
    for division in divisions {
      let vertical = division.width > division.height
      let length = vertical ? size.height : size.width
      let start = vertical ? division.minY : division.minX
      let end = vertical ? division.maxY : division.maxX
      if start >= length * 0.25, end <= length * 0.75 {
        return ColumnSplit(vertical: vertical, listLength: start, gap: end - start)
      }
    }
    return ColumnSplit(listLength: min(maxListWidth, size.width * 0.4), gap: 1)
  }

  static func read(_ proxy: GeometryProxy) -> ColumnSplit {
    var divisions: [CGRect] = []
    #if compiler(>=6.4)
      if #available(iOS 27.1, *) {
        divisions = proxy.reservedRegions(kind: .division, layoutDirectionBehavior: .fixed).map(\.frame)
      }
    #endif
    return make(size: proxy.size, divisions: divisions)
  }
}

@MainActor
final class ListPlace {
  private var tops: [String: CGFloat] = [:]
  private var settling: Task<Void, Never>?
  private var finishing: Task<Void, Never>?
  private var pending: (() -> Void)?
  private var held = false
  private(set) var top: String?

  func record(_ id: String, _ minY: CGFloat?) {
    if held, minY == nil { return }
    tops[id] = minY
    finishWhenRowsArrive()
    guard !held, settling == nil else { return }
    settling = Task {
      try? await Task.sleep(for: .milliseconds(250))
      guard !Task.isCancelled else { return }
      settling = nil
      top = tops.filter { $0.value >= 0 }.min { $0.value < $1.value }?.key
    }
  }

  func hold() {
    held = true
    tops = [:]
    finishing?.cancel()
    finishing = nil
    settling?.cancel()
    settling = nil
  }

  func restore(firstRow: String?, scroll: @escaping (String) -> Void) {
    pending = { [weak self] in
      guard let top = self?.top, top != firstRow else { return }
      scroll(top)
    }
    finishWhenRowsArrive()
  }

  private func finishWhenRowsArrive() {
    guard held, pending != nil, !tops.isEmpty, finishing == nil else { return }
    finishing = Task {
      try? await Task.sleep(for: .milliseconds(150))
      guard !Task.isCancelled else { return }
      pending?()
      pending = nil
      try? await Task.sleep(for: .milliseconds(150))
      guard !Task.isCancelled else { return }
      finishing = nil
      held = false
    }
  }
}

private struct ListPlaceKey: EnvironmentKey {
  static let defaultValue: ListPlace? = nil
}

extension EnvironmentValues {
  var listPlace: ListPlace? {
    get { self[ListPlaceKey.self] }
    set { self[ListPlaceKey.self] = newValue }
  }
}

private struct ListPlaceRow: ViewModifier {
  let id: String
  @Environment(\.listPlace) private var place

  func body(content: Content) -> some View {
    content
      .onGeometryChange(for: CGFloat.self) { $0.frame(in: .named(ListPlaceSpace.name)).minY } action: {
        place?.record(id, $0)
      }
      .onDisappear { place?.record(id, nil) }
  }
}

private enum ListPlaceSpace {
  static let name = "list-place"
}

private struct CommentsColumnKey: EnvironmentKey {
  static let defaultValue: CommentsColumn? = nil
}

extension EnvironmentValues {
  var commentsColumn: CommentsColumn? {
    get { self[CommentsColumnKey.self] }
    set { self[CommentsColumnKey.self] = newValue }
  }
}

extension UISearchTextField {
  @objc fileprivate func endSearchEditing() { resignFirstResponder() }
}

struct ListDetailView<Sidebar: View, Detail: View>: View {
  @Binding var path: [ScreenRoute]
  let firstRow: String?
  let emptyText: String
  let emptySymbol: String
  @ViewBuilder let sidebar: Sidebar
  @ViewBuilder let detail: (ScreenRoute) -> Detail
  @Environment(\.horizontalSizeClass) private var sizeClass
  @State private var split = ColumnSplit(listLength: ColumnSplit.maxListWidth, gap: 1)
  @State private var place = ListPlace()
  @State private var column = CommentsColumn()

  var body: some View {
    let columns = sizeClass == .regular
    let layout = columns && split.vertical ? AnyLayout(VStackLayout(spacing: 0)) : AnyLayout(HStackLayout(spacing: 0))
    layout {
      if columns {
        let edges: Edge.Set = split.vertical ? [] : .trailing
        NavigationStack { list.ignoresSafeArea(.container, edges: edges) }
          .accessibilityHidden(column.shown != nil)
          .overlay {
            if let panel = column.shown { CommentsContent(panel: panel, container: .column, edges: edges) }
          }
          .frame(width: split.vertical ? nil : split.listLength, height: split.vertical ? split.listLength : nil)
        Paper.border
          .frame(width: split.vertical ? nil : 1, height: split.vertical ? 1 : nil)
          .frame(width: split.vertical ? nil : split.gap, height: split.vertical ? split.gap : nil)
          .ignoresSafeArea()
      }
      NavigationStack(path: $path) {
        Group {
          if columns {
            DetailPlaceholder(text: emptyText, symbol: emptySymbol)
          } else {
            list
          }
        }
        .navigationDestination(for: ScreenRoute.self) { route in
          detail(route)
            .id(route)
            .ignoresSafeArea(.container, edges: columns && !split.vertical ? .leading : [])
            .navigationBarBackButtonHidden(columns && path.count == 1)
        }
      }
    }
    .background(Paper.canvas.ignoresSafeArea())
    .environment(\.commentsColumn, columns ? column : nil)
    .onChange(of: path, initial: true) { _, path in column.pathChanged(path) }
    .onChange(of: column.shown != nil) { _, shown in
      if shown {
        UIApplication.shared.sendAction(#selector(UISearchTextField.endSearchEditing), to: nil, from: nil, for: nil)
      }
    }
    .onChange(of: sizeClass) { _, _ in place.hold() }
    .onGeometryChange(for: ColumnSplit.self, of: ColumnSplit.read) { split = $0 }
  }

  private var list: some View {
    ScrollViewReader { proxy in
      sidebar
        .coordinateSpace(name: ListPlaceSpace.name)
        .environment(\.listPlace, place)
        .onAppear {
          place.restore(firstRow: firstRow) { proxy.scrollTo($0, anchor: .top) }
        }
    }
  }
}

struct ListDetailRow<Label: View>: View {
  let route: ScreenRoute
  let selected: Bool
  let open: () -> Void
  @ViewBuilder let label: Label
  @Environment(\.horizontalSizeClass) private var sizeClass

  var body: some View {
    if sizeClass == .regular {
      Button(action: open) {
        label.contentShape(Rectangle())
      }
      .listRowBackground(selected ? Paper.actionTint : Paper.surface)
      .accessibilityAddTraits(selected ? .isSelected : [])
    } else {
      NavigationLink(value: route) { label }
        .listRowBackground(Paper.surface)
    }
  }
}

private struct DetailPlaceholder: View {
  let text: String
  let symbol: String

  var body: some View {
    VStack(spacing: 12) {
      Image(systemName: symbol)
        .font(.largeTitle)
        .accessibilityHidden(true)
      Text(text)
        .font(.callout)
        .multilineTextAlignment(.center)
    }
    .foregroundStyle(Paper.textMuted)
    .padding(24)
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .background(Paper.canvas)
  }
}

private struct ReadingInsetKey: EnvironmentKey {
  static let defaultValue: CGFloat = 0
}

extension EnvironmentValues {
  var readingInset: CGFloat {
    get { self[ReadingInsetKey.self] }
    set { self[ReadingInsetKey.self] = newValue }
  }
}

enum ReadingColumn {
  static let maxWidth: CGFloat = 680

  static func inset(width: CGFloat, regular: Bool) -> CGFloat {
    regular ? max(0, (width - maxWidth) / 2) : 0
  }
}

private struct ReadableWidth: ViewModifier {
  let limited: Bool
  @Environment(\.readingInset) private var inset

  func body(content: Content) -> some View {
    content
      .frame(maxWidth: limited && inset > 0 ? ReadingColumn.maxWidth : .infinity, alignment: .leading)
      .padding(.leading, inset)
      .frame(maxWidth: .infinity, alignment: .leading)
  }
}

extension View {
  func readableWidth() -> some View {
    modifier(ReadableWidth(limited: true))
  }

  func columnWidth() -> some View {
    modifier(ReadableWidth(limited: false))
  }

  func keepsListPlace(_ id: String) -> some View {
    modifier(ListPlaceRow(id: id))
  }
}
