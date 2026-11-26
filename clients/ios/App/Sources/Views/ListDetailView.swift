import SwiftUI
import UIKit

enum ScreenRoute: Hashable, Sendable {
  case agent(AgentRoute)
  case artifact(ArtifactRoute)
  case space(ArtifactRoute)
  case recent
  case spaces

  var agentSlug: String? {
    if case .agent(let route) = self { return route.slug }
    return nil
  }

  var reader: ArtifactRoute? {
    switch self {
    case .artifact(let route), .space(let route): route
    case .agent, .recent, .spaces: nil
    }
  }

  var isListOnly: Bool { self == .recent || self == .spaces }

  var isList: Bool {
    if case .space = self { return true }
    return isListOnly
  }
}

struct ColumnSplit: Equatable {
  var vertical = false
  var listLength: CGFloat
  var gap: CGFloat

  func frames(in bounds: CGRect) -> (list: CGRect, gap: CGRect, detail: CGRect) {
    let length = vertical ? bounds.height : bounds.width
    let list = min(listLength, length)
    let space = min(gap, length - list)
    let rest = length - list - space
    guard vertical else {
      return (
        CGRect(x: bounds.minX, y: bounds.minY, width: list, height: bounds.height),
        CGRect(x: bounds.minX + list, y: bounds.minY, width: space, height: bounds.height),
        CGRect(x: bounds.minX + list + space, y: bounds.minY, width: rest, height: bounds.height)
      )
    }
    return (
      CGRect(x: bounds.minX, y: bounds.minY + rest + space, width: bounds.width, height: list),
      CGRect(x: bounds.minX, y: bounds.minY + rest, width: bounds.width, height: space),
      CGRect(x: bounds.minX, y: bounds.minY, width: bounds.width, height: rest)
    )
  }

  static let maxListWidth: CGFloat = 320

  static func make(size: CGSize, divisions: [CGRect]) -> ColumnSplit {
    for division in divisions {
      let vertical = division.width > division.height
      let length = vertical ? size.height : size.width
      let start = vertical ? division.minY : division.minX
      let end = vertical ? division.maxY : division.maxX
      if start >= length * 0.25, end <= length * 0.75 {
        return ColumnSplit(vertical: vertical, listLength: vertical ? length - end : start, gap: end - start)
      }
    }
    return ColumnSplit(listLength: min(maxListWidth, size.width * 0.4), gap: 1)
  }

  static func read(_ proxy: GeometryProxy, forced: CGRect? = nil) -> ColumnSplit {
    if let forced { return make(size: proxy.size, divisions: [forced]) }
    var divisions: [CGRect] = []
    #if compiler(>=6.4)
      if #available(iOS 27.1, *) {
        divisions = proxy.reservedRegions(kind: .division, layoutDirectionBehavior: .fixed).map(\.frame)
      }
    #endif
    return make(size: proxy.size, divisions: divisions)
  }
}

private struct ColumnsLayout: Layout {
  let split: ColumnSplit

  func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
    proposal.replacingUnspecifiedDimensions()
  }

  func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
    guard subviews.count == 3 else {
      for view in subviews { view.place(at: bounds.origin, proposal: ProposedViewSize(bounds.size)) }
      return
    }
    let frames = split.frames(in: bounds)
    for (view, frame) in zip(subviews, [frames.list, frames.gap, frames.detail]) {
      view.place(at: frame.origin, proposal: ProposedViewSize(frame.size))
    }
  }
}

@MainActor
final class PlaceBook {
  private var places: [String: ListPlace] = [:]

  func place(_ key: String) -> ListPlace {
    if let place = places[key] { return place }
    let place = ListPlace()
    places[key] = place
    return place
  }

  func hold() { places.values.forEach { $0.hold() } }
}

private struct PlaceBookKey: EnvironmentKey {
  static let defaultValue: PlaceBook? = nil
}

private struct OpensBesideKey: EnvironmentKey {
  static let defaultValue: ((ScreenRoute) -> Void)? = nil
}

private struct SpaceBesideKey: EnvironmentKey {
  static let defaultValue: String? = nil
}

private struct ForcedDivisionKey: EnvironmentKey {
  static let defaultValue: CGRect? = nil
}

private struct SpaceListBesideKey: EnvironmentKey {
  static let defaultValue = false
}

extension EnvironmentValues {
  var placeBook: PlaceBook? {
    get { self[PlaceBookKey.self] }
    set { self[PlaceBookKey.self] = newValue }
  }

  var opensBeside: ((ScreenRoute) -> Void)? {
    get { self[OpensBesideKey.self] }
    set { self[OpensBesideKey.self] = newValue }
  }

  var spaceListBeside: Bool {
    get { self[SpaceListBesideKey.self] }
    set { self[SpaceListBesideKey.self] = newValue }
  }

  var spaceBeside: String? {
    get { self[SpaceBesideKey.self] }
    set { self[SpaceBesideKey.self] = newValue }
  }

  var forcedDivision: CGRect? {
    get { self[ForcedDivisionKey.self] }
    set { self[ForcedDivisionKey.self] = newValue }
  }
}

struct PlacedList<Content: View>: View {
  let key: String
  var firstRow: String?
  @ViewBuilder let content: Content
  @Environment(\.placeBook) private var book

  var body: some View {
    if let place = book?.place(key) {
      ScrollViewReader { proxy in
        content
          .coordinateSpace(name: ListPlaceSpace.name)
          .environment(\.listPlace, place)
          .onAppear { place.restore(firstRow: firstRow) { proxy.scrollTo($0, anchor: .top) } }
      }
    } else {
      content
    }
  }
}

struct ListColumn {
  let path: Binding<[ScreenRoute]>
  let screen: (ScreenRoute) -> AnyView
  let placeholder: AnyView?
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

enum ListPlaceSpace {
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
  var browse: ListColumn?
  @ViewBuilder let sidebar: Sidebar
  @ViewBuilder let detail: (ScreenRoute) -> Detail
  @Environment(\.horizontalSizeClass) private var sizeClass
  @Environment(\.forcedDivision) private var forcedDivision
  @State private var split = ColumnSplit(listLength: ColumnSplit.maxListWidth, gap: 1)
  @State private var places = PlaceBook()
  @State private var column = CommentsColumn()
  @State private var folds = 0

  var body: some View {
    let columns = sizeClass == .regular
    ColumnsLayout(split: split) {
      if columns {
        let edges: Edge.Set = split.vertical ? [] : .trailing
        listColumn(edges)
          .accessibilityHidden(column.shown != nil)
          .overlay {
            if let panel = column.shown { CommentsContent(panel: panel, container: .column, edges: edges) }
          }
        Paper.border
          .frame(width: split.vertical ? nil : 1, height: split.vertical ? 1 : nil)
          .frame(maxWidth: .infinity, maxHeight: .infinity)
          .ignoresSafeArea()
      }
      NavigationStack(path: $path) {
        Group {
          if columns {
            placeholder
          } else {
            list
          }
        }
        .background { BarAnchor(turn: folds).accessibilityHidden(true) }
        .navigationDestination(for: ScreenRoute.self) { route in
          Group {
            if !route.isListOnly {
              detail(route)
            } else if columns {
              placeholder
            } else {
              browse?.screen(route)
            }
          }
          .id(route)
          .background { BarAnchor(turn: folds).accessibilityHidden(true) }
          .ignoresSafeArea(.container, edges: columns && !split.vertical ? .leading : [])
          .navigationBarBackButtonHidden(columns && hidesBack(route))
        }
      }
    }
    .background(Paper.canvas.ignoresSafeArea())
    .environment(\.placeBook, places)
    .environment(\.commentsColumn, columns ? column : nil)
    .onChange(of: path, initial: true) { _, path in column.pathChanged(path) }
    .onChange(of: column.shown != nil) { _, shown in
      if shown {
        UIApplication.shared.sendAction(#selector(UISearchTextField.endSearchEditing), to: nil, from: nil, for: nil)
      }
    }
    .onChange(of: sizeClass) { _, _ in
      places.hold()
      folds += 1
    }
    .onGeometryChange(for: ColumnSplit.self) { [forcedDivision] in ColumnSplit.read($0, forced: forcedDivision) } action: {
      split = $0
    }
  }

  private func hidesBack(_ route: ScreenRoute) -> Bool {
    route.isListOnly || path.count - path.prefix { $0.isListOnly }.count == 1
  }

  @ViewBuilder
  private func listColumn(_ edges: Edge.Set) -> some View {
    if let browse {
      NavigationStack(path: browse.path) {
        list.ignoresSafeArea(.container, edges: edges)
          .navigationDestination(for: ScreenRoute.self) { route in
            browse.screen(route).id(route).ignoresSafeArea(.container, edges: edges)
          }
      }
    } else {
      NavigationStack { list.ignoresSafeArea(.container, edges: edges) }
    }
  }

  @ViewBuilder
  private var placeholder: some View {
    if let custom = browse?.placeholder {
      custom
    } else {
      DetailPlaceholder(text: emptyText, symbol: emptySymbol)
    }
  }

  private var list: some View {
    PlacedList(key: "list", firstRow: firstRow) { sidebar }
  }
}

struct ListDetailRow<Label: View>: View {
  let route: ScreenRoute
  let selected: Bool
  let open: () -> Void
  @ViewBuilder let label: Label
  @Environment(\.horizontalSizeClass) private var sizeClass
  @Environment(\.opensBeside) private var opensBeside

  var body: some View {
    if sizeClass == .regular || opensBeside != nil {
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

struct DetailPlaceholder: View {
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
