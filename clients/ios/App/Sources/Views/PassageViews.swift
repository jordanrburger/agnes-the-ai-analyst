import AgnesCore
import SwiftUI
import UIKit
import WebKit

enum PassageTap {
  static let settle: Duration = .milliseconds(350)
}

struct PassageMarkKey: Equatable {
  let loaded: Bool
  let generation: Int
  let marks: [PassageMark]?
}

final class ReaderPageView: WKWebView {
  var offersComment: () -> Bool = { false }
  var onComment: (() -> Void)?

  override func buildMenu(with builder: any UIMenuBuilder) {
    super.buildMenu(with: builder)
    guard builder.system == .context, onComment != nil, offersComment() else { return }
    let action = UIAction(title: CommentText.comment, image: UIImage(systemName: "text.bubble")) { [weak self] _ in
      self?.onComment?()
    }
    builder.insertSibling(UIMenu(options: .displayInline, children: [action]), afterMenu: .standardEdit)
  }
}

struct PassageCommentButton: View {
  let busy: Bool
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Label(CommentText.comment, systemImage: "text.bubble")
        .font(.body.weight(.semibold))
        .padding(.horizontal, 18)
        .frame(minHeight: 48)
        .background(Capsule().fill(Paper.actionFill))
        .foregroundStyle(Paper.actionInk)
        .shadow(color: .black.opacity(0.2), radius: 6, y: 2)
    }
    .buttonStyle(.plain)
    .disabled(busy)
    .accessibilityLabel(CommentText.commentOnPassage)
  }
}

struct PassageNotice: View {
  let text: String

  var body: some View {
    Text(text)
      .font(.footnote)
      .foregroundStyle(Paper.text)
      .padding(12)
      .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surface))
      .overlay(RoundedRectangle(cornerRadius: 10).stroke(Paper.border))
      .onAppear { UIAccessibility.post(notification: .announcement, argument: text) }
  }
}

struct PassagePlaceView: View {
  let place: PassagePlace?
  let onShow: () -> Void

  var body: some View {
    switch place {
    case .found:
      Button(CommentText.showInText, action: onShow)
        .buttonStyle(.bordered)
        .frame(minHeight: 44)
    case .missing:
      note(CommentText.notInText)
    case .ambiguous:
      note(CommentText.severalInText)
    case nil:
      EmptyView()
    }
  }

  private func note(_ text: String) -> some View {
    Text(text).font(.footnote).foregroundStyle(Paper.textSecondary)
  }
}

struct PhraseButton: View {
  let passages: PassageReader
  let panel: CommentsPanel
  let container: CommentsContainer
  @State private var settled = false

  var body: some View {
    Button {
      panel.askingPhrase = true
    } label: {
      Label(CommentText.commentOnPhrase, systemImage: "text.quote").foregroundStyle(Paper.action)
    }
    .task {
      try? await Task.sleep(for: CommentsPanel.settle)
      settled = true
    }
    .alert(
      CommentText.commentOnPhrase,
      isPresented: Binding(
        get: { settled && panel.container == container && panel.askingPhrase },
        set: { if !$0, panel.container == container { panel.askingPhrase = false } })
    ) {
      TextField(CommentText.phrase, text: Binding(get: { panel.phrase }, set: { panel.phrase = $0 }))
        .textInputAutocapitalization(.never)
      Button(PhoneText.cancel, role: .cancel) {}
      Button(CommentText.comment) { Task { await find() } }
    }
    if let message = panel.phraseMessage {
      Text(message).font(.footnote).foregroundStyle(Paper.dangerInk)
    }
  }

  private func find() async {
    panel.phraseMessage = nil
    let turn = panel.turn
    switch await passages.find(panel.phrase) {
    case .success(let selection):
      panel.found(selection, turn: turn)
    case .failure(let failure):
      let text =
        switch failure {
        case .missing: CommentText.phraseMissing
        case .ambiguous: CommentText.phraseAmbiguous
        case .unreadable: CommentText.textUnreadable
        }
      if panel.notFound(text, turn: turn) {
        UIAccessibility.post(notification: .announcement, argument: text)
      }
    }
  }
}

private struct PassageLookup: Hashable {
  let composer: ObjectIdentifier
  let generation: Int?
}

struct PassageComposeView: View {
  let model: ArtifactCommentsModel
  let panel: CommentsPanel
  let selection: PassageSelection
  let onDocument: () -> Void
  @State private var discarding = false

  var body: some View {
    let composer = model.composer(threadID: nil, anchor: selection.anchor)
    ScrollView {
      VStack(alignment: .leading, spacing: 12) {
        Text(CommentText.scope(composer.target)).font(.footnote).foregroundStyle(Paper.textSecondary)
        CommentQuote(quote: selection.anchor.exact, stale: false)
        existing
        if composer.phase == .editing, composer.target.version != composer.shown.version {
          Text(CommentText.startedOn(composer.target.version, shown: composer.shown.version))
            .font(.footnote)
            .foregroundStyle(Paper.warnInk)
          Button(CommentText.useVersion(composer.shown.version)) { composer.useShownVersion() }
            .font(.footnote)
        }
      }
      .padding(16)
      .frame(maxWidth: .infinity, alignment: .leading)
    }
    .background(Paper.canvas)
    .task(id: PassageLookup(composer: ObjectIdentifier(composer), generation: panel.passages?.generation)) {
      await find(composer)
    }
    .navigationTitle(CommentText.commentOnPassage)
    .navigationBarTitleDisplayMode(.inline)
    .safeAreaInset(edge: .bottom, spacing: 0) {
      VStack(alignment: .leading, spacing: 8) {
        if model.mayComment {
          CommentComposerView(
            composer: composer, placeholder: CommentText.commentPlaceholder,
            focusesOnOpen: !model.isWaiting(anchor: selection.anchor))
          if composer.passageGone, !model.savesForLater {
            Text(CommentText.passageGone).font(.footnote).foregroundStyle(Paper.warnInk)
            ViewThatFits(in: .horizontal) {
              HStack(spacing: 8) { gone(composer) }
              VStack(alignment: .leading, spacing: 8) { gone(composer) }
            }
          }
          if composer.mayMoveToDocument {
            Button(CommentText.useDocument) {
              switch model.moveToDocument(composer) {
              case .merged: onDocument()
              case .busy: panel.refusal = CommentText.documentBusy
              case .tooManyMentions: panel.refusal = CommentText.tooManyToJoin
              case .otherVersion: panel.refusal = CommentText.otherVersion
              case .mentionsConflict: panel.refusal = CommentText.mentionsConflict
              }
            }
            .buttonStyle(.bordered)
            if let refusal = panel.refusal { Text(refusal).font(.footnote).foregroundStyle(Paper.warnInk) }
          }
        } else {
          ClosedComposerView(composer: composer, explain: model.listing?.mayComment == false)
        }
      }
      .padding(12)
      .background(Paper.surface)
    }
  }

  private func find(_ composer: CommentComposer) async {
    guard !model.savesForLater, model.isWaiting(anchor: selection.anchor),
      let passages = panel.passages, let place = await passages.locate(selection.anchor), !Task.isCancelled
    else { return }
    composer.passageGone = place.range == nil
  }

  @ViewBuilder
  private func gone(_ composer: CommentComposer) -> some View {
    Button(CommentText.keepForLater) { panel.setPath([], from: panel.container) }
      .buttonStyle(.bordered)
      .frame(minHeight: 44)
    Button(CommentText.discard, role: .destructive) { discarding = true }
      .buttonStyle(.bordered)
      .frame(minHeight: 44)
      .confirmationDialog(CommentText.discardTitle, isPresented: $discarding, titleVisibility: .visible) {
        Button(CommentText.discard, role: .destructive) {
          composer.discard()
          model.readWaiting()
          panel.setPath([], from: panel.container)
        }
        Button(PhoneText.cancel, role: .cancel) {}
      }
  }

  @ViewBuilder
  private var existing: some View {
    let threads = model.threads(on: selection)
    if !threads.isEmpty {
      VStack(alignment: .leading, spacing: 4) {
        Text(CommentText.onThisPassage(threads.count))
          .font(.footnote.weight(.semibold))
          .foregroundStyle(Paper.text)
        ForEach(threads) { thread in
          NavigationLink(value: CommentRoute.thread(thread.id)) {
            VStack(alignment: .leading, spacing: 2) {
              Text(thread.body.prefix(200)).font(.subheadline).foregroundStyle(Paper.text).lineLimit(2)
              HStack {
                Text(thread.authorName).font(.caption).foregroundStyle(Paper.textMuted)
                Spacer()
                Text(CommentText.replyInstead).font(.caption.weight(.semibold)).foregroundStyle(Paper.action)
              }
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
          }
          .buttonStyle(.plain)
          .accessibilityElement(children: .combine)
        }
      }
      .padding(12)
      .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surface))
    }
  }
}
