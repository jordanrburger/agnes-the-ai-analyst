import SwiftUI

struct ChatInspectorView: View {
  @ObservedObject var model: ChatModel
  @State private var tab = Tab.turn

  enum Tab: String, CaseIterable, Identifiable {
    case turn = "Turn"
    case session = "Session"
    case raw = "Raw"
    var id: String { rawValue }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      Picker("", selection: $tab) {
        ForEach(Tab.allCases) { Text($0.rawValue).tag($0) }
      }
      .pickerStyle(.segmented)
      .labelsHidden()

      ScrollView {
        VStack(alignment: .leading, spacing: 10) {
          switch tab {
          case .turn: turnSection
          case .session: sessionSection
          case .raw: rawSection
          }
        }
        .padding(.bottom, 12)
      }
      Spacer(minLength: 0)
    }
    .padding(14)
    .frame(minWidth: AgnesTheme.inspectorWidth)
    .background(AgnesTheme.surface)
  }

  private var turnSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      InspectorHeading(title: "Turn", subtitle: model.turn.opID ?? "idle")
      InspectorMetric(label: "State", value: model.turn.isActive ? "running" : "idle")
      InspectorMetric(label: "Pending cancel", value: model.pending.cancel?.opID ?? "—")
      InspectorMetric(label: "Pending upload", value: model.pending.upload ?? "—")
      InspectorMetric(label: "Pending history", value: model.pending.history ?? "—")
      InspectorMetric(
        label: "Execution may continue",
        value: model.currentState.executionMayContinue ? "yes" : "no")
    }
  }

  private var sessionSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      InspectorHeading(
        title: "Session", subtitle: model.sessionInfo?.sessionID ?? "not connected")
      InspectorMetric(label: "State", value: model.sessionInfo?.state ?? "—")
      InspectorMetric(label: "Agent", value: model.agentForCurrentConversation?.slug ?? "—")
      InspectorMetric(label: "Resumed", value: (model.sessionInfo?.resumed ?? false) ? "yes" : "no")
      InspectorMetric(
        label: "Retained stdout", value: "\(model.currentState.retainedBytes.formatted()) bytes")
      InspectorMetric(
        label: "History truncated", value: model.currentState.historyTruncated ? "yes" : "no")
      if let fatal = model.currentState.lastFatal {
        InspectorMetric(label: "Fatal", value: fatal)
      }
      if let disconnection = model.currentState.lastDisconnection {
        InspectorMetric(label: "Disconnected", value: disconnection)
      }
      if !model.currentState.stderrTail.isEmpty {
        Text("stderr tail").font(.caption.weight(.semibold))
        CodeBlock(text: model.currentState.stderrTail).frame(height: 160)
      }
    }
  }

  private var rawSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      let inspectable = model.currentState.items.filter { $0.raw != nil }
      if inspectable.isEmpty {
        InspectorEmpty(
          icon: "curlybraces",
          title: "No raw records yet",
          message: "Tool calls, unknown events and refused commands appear here.")
      } else {
        ForEach(inspectable) { item in
          DisclosureGroup(item.text) {
            if let raw = item.raw { LazyRawJSONView(raw: raw).frame(height: 200) }
          }
          .font(.caption)
        }
      }
    }
  }
}
