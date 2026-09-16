import SwiftUI

struct ChatInspectorView: View {
  @ObservedObject var model: ChatModel
  @State private var tab = Tab.turn

  enum Tab: CaseIterable, Identifiable {
    case turn
    case session
    case raw

    /// Deferred wave, B8: the three tab labels now come from the catalog
    /// (`desktop_only` — this developer-only protocol inspector has no web
    /// equivalent) instead of being the enum's own raw string values.
    var label: String {
      switch self {
      case .turn: Vocabulary.desktopInspectorTabTurn
      case .session: Vocabulary.desktopInspectorTabSession
      case .raw: Vocabulary.desktopInspectorTabRaw
      }
    }

    var id: String { label }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      // No string literal here (spec section 4's literal scan no longer
      // exempts this file, deferred wave B8) — the label is hidden anyway,
      // so the label-less initializer says that directly instead of
      // passing an empty string for `.labelsHidden()` to hide.
      Picker(selection: $tab) {
        ForEach(Tab.allCases) { Text($0.label).tag($0) }
      } label: {
        EmptyView()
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
      InspectorHeading(title: Tab.turn.label, subtitle: model.turn.opID ?? "idle")
      InspectorMetric(
        label: Vocabulary.desktopInspectorState, value: model.turn.isActive ? "running" : "idle")
      InspectorMetric(
        label: Vocabulary.desktopInspectorPendingCancel, value: model.pending.cancel?.opID ?? "—")
      InspectorMetric(
        label: Vocabulary.desktopInspectorPendingUpload, value: model.pending.upload ?? "—")
      InspectorMetric(
        label: Vocabulary.desktopInspectorPendingHistory, value: model.pending.history ?? "—")
      InspectorMetric(
        label: Vocabulary.desktopInspectorExecutionMayContinue,
        value: model.currentState.executionMayContinue ? "yes" : "no")
    }
  }

  private var sessionSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      InspectorHeading(
        title: Tab.session.label, subtitle: model.sessionInfo?.sessionID ?? "not connected")
      InspectorMetric(label: Vocabulary.desktopInspectorState, value: model.sessionInfo?.state ?? "—")
      InspectorMetric(
        label: Vocabulary.desktopInspectorAgent,
        value: model.agentForCurrentConversation?.slug ?? "—")
      InspectorMetric(
        label: Vocabulary.desktopInspectorResumed,
        value: (model.sessionInfo?.resumed ?? false) ? "yes" : "no")
      InspectorMetric(
        label: Vocabulary.desktopInspectorRetainedStdout,
        value: "\(model.currentState.retainedBytes.formatted()) bytes")
      InspectorMetric(
        label: Vocabulary.desktopInspectorHistoryTruncated,
        value: model.currentState.historyTruncated ? "yes" : "no")
      if let fatal = model.currentState.lastFatal {
        InspectorMetric(label: Vocabulary.desktopInspectorFatal, value: fatal)
      }
      if let disconnection = model.currentState.lastDisconnection {
        InspectorMetric(label: Vocabulary.desktopInspectorDisconnected, value: disconnection)
      }
      if !model.currentState.stderrTail.isEmpty {
        Text(Vocabulary.desktopInspectorStderrTail).font(.caption.weight(.semibold))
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
          title: Vocabulary.desktopInspectorNoRawTitle,
          message: Vocabulary.desktopInspectorNoRawMessage)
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
