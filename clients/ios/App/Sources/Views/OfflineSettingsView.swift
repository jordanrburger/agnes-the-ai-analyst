import SwiftUI

struct OfflineSettingsView: View {
  @Environment(AppModel.self) private var app
  let origin: String
  @State private var turningOff = false
  @State private var removingRecent = false
  @State private var removingAll = false

  var body: some View {
    let usage = app.offline.usage(origin)
    let recent = app.offline.recent(origin)
    List {
      Section {
        Toggle(OfflineText.savesAutomatically, isOn: Binding(get: { saves }, set: choose))
          .tint(Paper.actionFill)
          .listRowBackground(Paper.surface)
          .confirmationDialog(OfflineText.turnOffTitle, isPresented: $turningOff, titleVisibility: .visible) {
            Button(OfflineText.turnOffRemove, role: .destructive) {
              app.offline.setSavesAutomatically(false, origin: origin)
              app.offline.removeRecent(origin)
            }
            Button(OfflineText.turnOffKeep) { app.offline.setSavesAutomatically(false, origin: origin) }
            Button(PhoneText.cancel, role: .cancel) {}
          } message: {
            Text(OfflineText.turnOffMessage)
          }
      } footer: {
        VStack(alignment: .leading, spacing: 8) {
          Text(OfflineText.savesAutomaticallyHint).foregroundStyle(Paper.textMuted)
          if let obstacle = app.offline.obstacle(origin) {
            Text(OfflineText.obstacle(obstacle)).foregroundStyle(Paper.warnInk)
          }
        }
      }
      Section {
        LabeledContent(OfflineText.savedByYou, value: OfflineText.size(usage.manual)).listRowBackground(Paper.surface)
        LabeledContent(OfflineText.recentlyRead, value: OfflineText.size(usage.automatic))
          .listRowBackground(Paper.surface)
      } header: {
        Text(OfflineText.storage).foregroundStyle(Paper.textMuted)
      }
      Section {
        Button(OfflineText.removeRecent, role: .destructive) { removingRecent = true }
          .disabled(recent.isEmpty)
          .listRowBackground(Paper.surface)
          .confirmationDialog(
            OfflineText.removeRecentTitle, isPresented: $removingRecent, titleVisibility: .visible
          ) {
            Button(OfflineText.removeRecent, role: .destructive) { app.offline.removeRecent(origin) }
            Button(PhoneText.cancel, role: .cancel) {}
          } message: {
            Text(OfflineText.removeRecentMessage)
          }
        Button(OfflineText.removeAll, role: .destructive) { removingAll = true }
          .disabled(app.offline.copies(origin: origin).isEmpty)
          .listRowBackground(Paper.surface)
          .confirmationDialog(OfflineText.removeAllTitle, isPresented: $removingAll, titleVisibility: .visible) {
            Button(OfflineText.removeAll, role: .destructive) { app.offline.removeAll(origin) }
            Button(PhoneText.cancel, role: .cancel) {}
          } message: {
            Text(OfflineText.removeAllMessage)
          }
      }
    }
    .listStyle(.insetGrouped)
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .navigationTitle(OfflineText.settings)
    .navigationBarTitleDisplayMode(.inline)
  }

  private var saves: Bool { app.offline.savesAutomatically(origin) }

  private func choose(_ on: Bool) {
    if on || app.offline.recent(origin).isEmpty {
      app.offline.setSavesAutomatically(on, origin: origin)
    } else {
      turningOff = true
    }
  }
}
