import SwiftUI
import UIKit

struct WaitingCommentsView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  @State private var waiting: [WaitingComment] = []
  @State private var discarding: WaitingComment?
  @State private var failed = false

  var body: some View {
    List {
      Section {
        ForEach(waiting) { comment in
          Button {
            open(comment)
          } label: {
            row(comment)
          }
          .swipeActions(edge: .trailing, allowsFullSwipe: false) { discardButton(comment) }
          .contextMenu {
            Button {
              UIPasteboard.general.string = comment.text
            } label: {
              Label(CommentText.copyText, systemImage: "doc.on.doc")
            }
            discardButton(comment)
          }
          .listRowBackground(Paper.surface)
        }
        if waiting.isEmpty {
          ListMessage(title: nil, message: CommentText.noneWaiting).listRowBackground(Paper.surface)
        }
      } footer: {
        if failed { Text(CommentText.discardFailed).foregroundStyle(Paper.dangerInk) }
      }
    }
    .listStyle(.insetGrouped)
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .navigationTitle(CommentText.waitingTitle)
    .navigationBarTitleDisplayMode(.inline)
    .onAppear(perform: read)
    .onChange(of: app.commentDrafts.turn) { _, _ in read() }
    .confirmationDialog(
      discarding?.mayHaveBeenSent == true ? CommentText.sentDiscardTitle : CommentText.discardTitle,
      isPresented: Binding(get: { discarding != nil }, set: { if !$0 { discarding = nil } }),
      titleVisibility: .visible, presenting: discarding
    ) { comment in
      Button(CommentText.discard, role: .destructive) { discard(comment) }
      Button(PhoneText.cancel, role: .cancel) {}
    }
  }

  private var scope: CommentDraftScope { app.commentDrafts.scope(for: session) }

  private func read() { waiting = scope.waiting }

  private func discard(_ comment: WaitingComment) {
    failed = !scope.discard(comment.key)
    read()
  }

  private func open(_ comment: WaitingComment) {
    guard let account = app.selectedAccount else { return }
    app.showArtifact(
      ArtifactRoute(id: comment.place.artifactID, title: comment.title ?? "", pageID: comment.place.pageID,
        waiting: comment),
      in: account)
  }

  private func row(_ comment: WaitingComment) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      if let title = comment.title {
        Text(title).font(.subheadline.weight(.semibold)).foregroundStyle(Paper.text).lineLimit(2)
      }
      WaitingCommentRow(comment: comment, here: true, offline: !app.offline.network.reachable)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .contentShape(Rectangle())
    .accessibilityElement(children: .combine)
  }

  @ViewBuilder
  private func discardButton(_ comment: WaitingComment) -> some View {
    if comment.state != .sending {
      Button {
        discarding = comment
      } label: {
        Label(CommentText.discard, systemImage: "trash")
      }
      .tint(Paper.dangerInk)
    }
  }
}
