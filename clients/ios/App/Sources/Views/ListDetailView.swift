import SwiftUI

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
  var listWidth: CGFloat
  var gap: CGFloat

  static let maxListWidth: CGFloat = 320

  static func make(width: CGFloat, division: ClosedRange<CGFloat>?) -> ColumnSplit {
    if let division, division.lowerBound >= width * 0.25, division.upperBound <= width * 0.75 {
      return ColumnSplit(listWidth: division.lowerBound, gap: division.upperBound - division.lowerBound)
    }
    return ColumnSplit(listWidth: min(maxListWidth, width * 0.4), gap: 1)
  }

  static func read(_ proxy: GeometryProxy) -> ColumnSplit {
    var division: ClosedRange<CGFloat>?
    #if compiler(>=6.4)
      if #available(iOS 27.1, *) {
        division = proxy.reservedRegions(kind: .division, layoutDirectionBehavior: .fixed)
          .first { $0.frame.height > $0.frame.width }
          .map { $0.frame.minX...$0.frame.maxX }
      }
    #endif
    return make(width: proxy.size.width, division: division)
  }
}

struct ListDetailView<Sidebar: View, Detail: View>: View {
  @Binding var path: [ScreenRoute]
  let emptyText: String
  let emptySymbol: String
  @ViewBuilder let sidebar: Sidebar
  @ViewBuilder let detail: (ScreenRoute) -> Detail
  @Environment(\.horizontalSizeClass) private var sizeClass
  @State private var split = ColumnSplit(listWidth: ColumnSplit.maxListWidth, gap: 1)

  var body: some View {
    let columns = sizeClass == .regular
    HStack(spacing: 0) {
      if columns {
        NavigationStack { sidebar.ignoresSafeArea(.container, edges: .trailing) }
          .frame(width: split.listWidth)
        Paper.border
          .frame(width: 1)
          .frame(width: split.gap)
          .ignoresSafeArea()
      }
      NavigationStack(path: $path) {
        Group {
          if columns {
            DetailPlaceholder(text: emptyText, symbol: emptySymbol)
          } else {
            sidebar
          }
        }
        .navigationDestination(for: ScreenRoute.self) { route in
          detail(route)
            .id(route)
            .ignoresSafeArea(.container, edges: columns ? .leading : [])
            .navigationBarBackButtonHidden(columns && path.count == 1)
        }
      }
    }
    .background(Paper.canvas.ignoresSafeArea())
    .onGeometryChange(for: ColumnSplit.self, of: ColumnSplit.read) { split = $0 }
  }
}

struct ListDetailRow<Label: View>: View {
  let selected: Bool
  let action: () -> Void
  @ViewBuilder let label: Label
  @Environment(\.horizontalSizeClass) private var sizeClass

  var body: some View {
    let columns = sizeClass == .regular
    Button(action: action) {
      HStack(spacing: 8) {
        label
        if !columns {
          Image(systemName: "chevron.right")
            .font(.footnote.weight(.semibold))
            .foregroundStyle(Paper.textMuted)
            .accessibilityHidden(true)
        }
      }
      .contentShape(Rectangle())
    }
    .listRowBackground(columns && selected ? Paper.actionTint : Paper.surface)
    .accessibilityAddTraits(columns && selected ? .isSelected : [])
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

extension View {
  func readableWidth() -> some View {
    frame(maxWidth: 680, alignment: .leading)
      .frame(maxWidth: .infinity)
  }
}
