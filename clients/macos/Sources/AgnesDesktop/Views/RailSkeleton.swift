import AgnesCore
import SwiftUI

struct RailSkeletonRows: View {
  var count = 2
  var showsDetailLine = false

  private static let widths: [CGFloat] = [0.62, 0.44, 0.54]

  var body: some View {
    VStack(alignment: .leading, spacing: 2) {
      ForEach(0..<count, id: \.self) { index in
        row(width: Self.widths[index % Self.widths.count])
      }
    }
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(Vocabulary.desktopLoading)
  }

  private func row(width: CGFloat) -> some View {
    GeometryReader { geometry in
      HStack(spacing: 8) {
        bar(width: 14, height: 14)
        VStack(alignment: .leading, spacing: 4) {
          bar(width: max(0, geometry.size.width - 40) * width, height: 9)
          if showsDetailLine {
            bar(width: max(0, geometry.size.width - 40) * width * 0.6, height: 7)
          }
        }
        Spacer(minLength: 0)
      }
      .frame(maxHeight: .infinity, alignment: .center)
    }
    .frame(height: showsDetailLine ? AgnesTheme.railRowHeight + 4 : AgnesTheme.railRowHeight)
    .padding(.horizontal, AgnesTheme.compactSpacing)
  }

  private func bar(width: CGFloat, height: CGFloat) -> some View {
    RoundedRectangle(cornerRadius: height / 2)
      .fill(AgnesTheme.surfaceSunken)
      .frame(width: width, height: height)
  }
}
