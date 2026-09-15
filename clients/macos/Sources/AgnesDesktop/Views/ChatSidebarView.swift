import SwiftUI

struct ChatSidebarView: View {
  @ObservedObject var model: ChatModel
  @State private var search = ""
  @State private var manualSlug = ""

  private var rows: [ConversationRow] {
    let needle = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard !needle.isEmpty else { return model.conversations }
    return model.conversations.filter { $0.displayTitle.lowercased().contains(needle) }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      Button {
        model.isAgentPickerPresented = true
      } label: {
        Label("New chat", systemImage: "square.and.pencil")
          .frame(maxWidth: .infinity)
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .disabled(model.isTransitioning)
      .popover(isPresented: $model.isAgentPickerPresented, arrowEdge: .bottom) {
        agentPicker
      }

      TextField("Search conversations", text: $search)
        .textFieldStyle(.roundedBorder)

      if let error = model.conversationsError {
        Text(error)
          .font(.caption)
          .foregroundStyle(.orange)
          .fixedSize(horizontal: false, vertical: true)
      }

      // `List(rows, selection:)` isn't used here: with a constant binding it
      // can never own selection, and every row is a plain-styled `Button`,
      // so `List` also draws no selection chrome of its own — the open
      // conversation would look identical to every other row (round 1,
      // Minor 1). The row's own background does that job instead.
      List(rows) { row in
        let isSelected = row.id == model.selectedConversationID
        Button {
          Task { await model.select(conversationID: row.id) }
        } label: {
          VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
              // `pinned` is `nil` when the listing row did not carry the
              // field (Task 6 Finding 10) — a missing value never shows as
              // "not pinned", it simply shows nothing.
              if row.pinned == true { Image(systemName: "pin.fill").font(.caption2) }
              Text(row.displayTitle)
                .font(.system(size: 13, weight: .medium))
                .lineLimit(1)
            }
            HStack(spacing: 6) {
              Text(model.agents.first { $0.id == row.agentID }?.slug ?? "no agent")
                .font(.caption2)
                .foregroundStyle(AgnesTheme.textMuted)
              if let count = row.messageCount {
                Text("\(count) messages")
                  .font(.caption2)
                  .foregroundStyle(AgnesTheme.textMuted)
              }
              if !row.isResumable {
                Text("read-only")
                  .font(.caption2)
                  .foregroundStyle(.orange)
              }
            }
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .padding(.vertical, 4)
        .padding(.horizontal, 6)
        .background(
          isSelected ? AgnesTheme.actionTint : .clear,
          in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
      }
      .listStyle(.sidebar)

      Button {
        Task {
          await model.refreshConversations()
          await model.refreshAgents()
        }
      } label: {
        Label("Refresh", systemImage: "arrow.clockwise")
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
    }
    .padding(12)
    .frame(minWidth: AgnesTheme.sidebarWidth)
    .background(AgnesTheme.surface)
    .task {
      await model.refreshConversations()
      await model.refreshAgents()
    }
  }

  private var agentPicker: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text("Start a conversation")
        .font(.headline)
      if let error = model.agentsError {
        Text(error)
          .font(.caption)
          .foregroundStyle(.orange)
      }
      ForEach(model.agents) { agent in
        Button {
          model.isAgentPickerPresented = false
          Task { await model.openNew(agentSlug: agent.slug) }
        } label: {
          VStack(alignment: .leading, spacing: 2) {
            Text(agent.name).font(.system(size: 13, weight: .medium))
            Text(agent.slug).font(.caption2.monospaced()).foregroundStyle(AgnesTheme.textMuted)
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
      }
      Divider()
      HStack {
        TextField("agent-slug", text: $manualSlug)
          .textFieldStyle(.roundedBorder)
        Button("Open") {
          let slug = manualSlug.trimmingCharacters(in: .whitespacesAndNewlines)
          guard !slug.isEmpty else { return }
          model.isAgentPickerPresented = false
          Task { await model.openNew(agentSlug: slug) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
      }
    }
    .padding(14)
    .frame(width: 320)
  }
}
