import AgnesCore
import SwiftUI
import UIKit

struct WebDestination: Identifiable {
  let title: String
  let symbol: String
  let path: String

  var id: String { path }

  static let all: [WebDestination] = [
    WebDestination(title: PhoneText.webSettings, symbol: "gearshape", path: PhoneText.settingsPath),
    WebDestination(title: Vocabulary.railInbox, symbol: "tray", path: Vocabulary.Path.inbox),
    WebDestination(title: Vocabulary.railLibrary, symbol: "books.vertical", path: PhoneText.libraryPath),
    WebDestination(title: PhoneText.webKnowledge, symbol: "brain", path: PhoneText.knowledgePath),
    WebDestination(title: PhoneText.webWorkflows, symbol: "flowchart", path: PhoneText.workflowsPath),
    WebDestination(title: Vocabulary.railChannelsHeading, symbol: "number", path: Vocabulary.Path.channels),
    WebDestination(title: PhoneText.webDocumentation, symbol: "book", path: Vocabulary.Path.documentation),
    WebDestination(title: PhoneText.webWhatsNew, symbol: "sparkles", path: Vocabulary.Path.whatsNew),
  ]
}

struct MoreView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  @State private var confirmingSignOut = false
  @State private var signingOut = false
  @State private var waiting = 0

  var body: some View {
    NavigationStack {
      List {
        Section {
          VStack(alignment: .leading, spacing: 2) {
            Text(session.email)
              .font(.headline)
              .foregroundStyle(Paper.text)
            Text(session.displayHost)
              .font(.subheadline)
              .foregroundStyle(Paper.textMuted)
          }
          .padding(.vertical, 2)
          .accessibilityElement(children: .combine)
          .listRowBackground(Paper.surface)
          webRow(title: PhoneText.openAgnesInSafari, symbol: "safari", path: "/", primary: true)
        }
        if app.offline.offersSettings(session.origin) {
          Section {
            NavigationLink {
              OfflineSettingsView(origin: session.origin)
            } label: {
              Label(OfflineText.settings, systemImage: "arrow.down.circle").foregroundStyle(Paper.text)
            }
            .listRowBackground(Paper.surface)
          }
        }
        if waiting > 0 {
          Section {
            NavigationLink {
              WaitingCommentsView(session: session)
            } label: {
              Label(CommentText.waiting(waiting), systemImage: "text.bubble").foregroundStyle(Paper.text)
            }
            .listRowBackground(Paper.surface)
          }
        }
        Section {
          ForEach(WebDestination.all) { destination in
            webRow(title: destination.title, symbol: destination.symbol, path: destination.path, primary: false)
          }
        } header: {
          Text(PhoneText.onTheWeb)
            .foregroundStyle(Paper.textMuted)
        } footer: {
          Text(PhoneText.pagesOpenInSafari)
            .foregroundStyle(Paper.textMuted)
        }
        if app.push.canEnable {
          Section {
            Button {
              Task { await app.push.enableNotifications() }
            } label: {
              Label(PhoneText.enableNotifications, systemImage: "bell")
                .foregroundStyle(Paper.action)
            }
            .listRowBackground(Paper.surface)
          }
        }
        Section {
          Button(PhoneText.signOut, role: .destructive) { confirmingSignOut = true }
            .foregroundStyle(Paper.dangerInk)
            .disabled(signingOut)
            .listRowBackground(Paper.surface)
        }
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.moreTitle)
      .onAppear(perform: readWaiting)
      .onChange(of: app.commentDrafts.turn) { _, _ in readWaiting() }
      .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
    }
    .tint(Paper.action)
  }

  private func readWaiting() { waiting = app.commentDrafts.scope(for: session).waiting.count }

  private func webRow(title: String, symbol: String, path: String, primary: Bool) -> some View {
    let target = app.api?.resolve(path)
    return Button {
      if let target { UIApplication.shared.open(target) }
    } label: {
      HStack(spacing: 12) {
        Image(systemName: symbol)
          .frame(width: 24)
          .foregroundStyle(primary ? Paper.action : Paper.textSecondary)
          .accessibilityHidden(true)
        Text(title)
          .font(primary ? .body.weight(.semibold) : .body)
          .foregroundStyle(primary ? Paper.action : Paper.text)
        Spacer(minLength: 8)
        Image(systemName: "arrow.up.right")
          .font(.footnote.weight(.semibold))
          .foregroundStyle(Paper.textMuted)
          .accessibilityHidden(true)
      }
      .contentShape(Rectangle())
    }
    .disabled(target == nil)
    .accessibilityHint(PhoneText.appOpensInSafari)
    .listRowBackground(Paper.surface)
  }
}
