import AgnesCore
import Charts
import SwiftUI
import UIKit

struct AnswerChartView: View {
  let spec: AnswerChartSpec
  @State private var expanded = false

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack(alignment: .top, spacing: 8) {
        Image(systemName: icon)
          .foregroundStyle(Paper.textMuted)
          .accessibilityHidden(true)
        VStack(alignment: .leading, spacing: 2) {
          Text(spec.displayTitle)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Paper.text)
          Text(spec.meta)
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
        }
        Spacer(minLength: 8)
        Button {
          expanded = true
        } label: {
          Image(systemName: "arrow.up.left.and.arrow.down.right")
            .frame(width: 28, height: 28)
        }
        .buttonStyle(.plain)
        .foregroundStyle(Paper.textSecondary)
        .accessibilityLabel("\(ChatText.expand) \(spec.displayTitle)")
        CopyButton(text: spec.tsv, label: ChatText.copyData)
      }
      ChartPlot(spec: spec, height: 260)
    }
    .padding(12)
    .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surface))
    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Paper.border))
    .accessibilityElement(children: .contain)
    .accessibilityLabel(spec.displayTitle)
    .sheet(isPresented: $expanded) {
      NavigationStack {
        ScrollView {
          ChartPlot(spec: spec, height: 420)
            .padding()
        }
        .background(Paper.canvas)
        .navigationTitle(spec.displayTitle)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
          ToolbarItem(placement: .confirmationAction) {
            Button(ChatText.done) { expanded = false }
          }
        }
      }
    }
  }

  private var icon: String {
    switch spec.kind {
    case .bar, .stacked: "chart.bar"
    case .line, .area: "chart.xyaxis.line"
    case .pie: "chart.pie"
    }
  }
}

struct ChartPlot: View {
  struct Point: Identifiable {
    let id: Int
    let x: String
    let series: String
    let value: Double
  }

  let spec: AnswerChartSpec
  let height: CGFloat

  static func stacksSeries(_ kind: AnswerChartSpec.Kind) -> Bool { kind == .stacked }

  static let palette: [Color] = [
    Paper.action, Paper.assistant, Paper.successInk, Paper.warnInk, Paper.infoInk, Paper.dangerInk,
    Paper.kindPageMark, Paper.kindAppMark,
  ]

  private var points: [Point] {
    var result: [Point] = []
    for row in spec.data {
      let x = row[spec.xKey]?.label ?? ""
      for key in spec.series {
        guard let value = row[key]?.number else { continue }
        result.append(Point(id: result.count, x: x, series: spec.seriesName(key), value: value))
      }
    }
    return result
  }

  private var domain: [String] {
    var seen: [String] = []
    let names = spec.kind == .pie ? points.map(\.x) : spec.series.map(spec.seriesName)
    for name in names where !seen.contains(name) { seen.append(name) }
    return seen
  }

  private var colors: [Color] {
    domain.indices.map { Self.palette[$0 % Self.palette.count] }
  }

  var body: some View {
    chart
      .chartForegroundStyleScale(domain: domain, range: colors)
      .chartLegend(spec.kind == .pie || spec.series.count > 1 ? .visible : .hidden)
      .frame(height: height)
  }

  @ViewBuilder
  private var chart: some View {
    let xName = AnswerChartSpec.readableName(spec.xKey)
    switch spec.kind {
    case .pie:
      Chart(points) { point in
        SectorMark(angle: .value(point.series, point.value), innerRadius: .ratio(0.58), angularInset: 1)
          .foregroundStyle(by: .value(xName, point.x))
          .accessibilityLabel(point.x)
          .accessibilityValue(format(point.value))
      }
    case .line:
      Chart(points) { point in
        LineMark(x: .value(xName, point.x), y: .value(point.series, point.value))
          .foregroundStyle(by: .value("Series", point.series))
          .symbol(by: .value("Series", point.series))
          .accessibilityLabel("\(point.series), \(point.x)")
          .accessibilityValue(format(point.value))
      }
      .chartYAxis { valueAxis }
    case .area:
      Chart(points) { point in
        AreaMark(
          x: .value(xName, point.x), y: .value(point.series, point.value),
          stacking: Self.stacksSeries(spec.kind) ? .standard : .unstacked
        )
        .foregroundStyle(by: .value("Series", point.series))
        .opacity(Self.stacksSeries(spec.kind) ? 0.8 : 0.45)
          .accessibilityLabel("\(point.series), \(point.x)")
          .accessibilityValue(format(point.value))
      }
      .chartYAxis { valueAxis }
    case .bar, .stacked:
      Chart(points) { point in
        if !Self.stacksSeries(spec.kind), spec.series.count > 1 {
          BarMark(x: .value(xName, point.x), y: .value(point.series, point.value))
            .foregroundStyle(by: .value("Series", point.series))
            .position(by: .value("Series", point.series))
            .accessibilityLabel("\(point.series), \(point.x)")
            .accessibilityValue(format(point.value))
        } else {
          BarMark(x: .value(xName, point.x), y: .value(point.series, point.value))
            .foregroundStyle(by: .value("Series", point.series))
            .accessibilityLabel("\(point.series), \(point.x)")
            .accessibilityValue(format(point.value))
        }
      }
      .chartYAxis { valueAxis }
    }
  }

  private var valueAxis: some AxisContent {
    AxisMarks { value in
      AxisGridLine()
      AxisValueLabel {
        if let number = value.as(Double.self) { Text(format(number)) }
      }
    }
  }

  private func format(_ value: Double) -> String {
    switch spec.unit {
    case .percent:
      return (value / 100).formatted(.percent.precision(.fractionLength(0...1)))
    default:
      return abs(value) >= 10_000
        ? value.formatted(.number.notation(.compactName).precision(.fractionLength(0...1)))
        : value.formatted(.number.precision(.fractionLength(0...1)))
    }
  }
}
