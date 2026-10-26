import AgnesCore
import SwiftUI

struct AgentActivityIndicator: View {
  @Environment(\.accessibilityReduceMotion) private var reduceMotion

  private static let step: TimeInterval = 0.35

  var body: some View {
    TimelineView(.periodic(from: .now, by: Self.step)) { context in
      let phase =
        reduceMotion ? -1 : Int(context.date.timeIntervalSinceReferenceDate / Self.step) % 3
      HStack(spacing: 3) {
        ForEach(0..<3, id: \.self) { index in
          Circle()
            .fill(AgnesTheme.assistant)
            .frame(width: 5, height: 5)
            .opacity(phase == index ? 1 : 0.35)
        }
      }
      .animation(.easeInOut(duration: 0.3), value: phase)
    }
    .accessibilityHidden(true)
  }
}

struct TurnWorkingLabel: View {
  let startedAt: Date?

  var body: some View {
    TimelineView(.periodic(from: .now, by: 1)) { context in
      let seconds = startedAt.map { max(0, Int(context.date.timeIntervalSince($0))) } ?? 0
      HStack(spacing: 8) {
        AgentActivityIndicator()
        Text(
          seconds < 1
            ? Vocabulary.chatTurnWorking : Vocabulary.chatTurnWorkingElapsed(seconds: seconds)
        )
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
      }
    }
  }
}
