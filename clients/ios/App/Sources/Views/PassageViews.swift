import SwiftUI
import UIKit
import WebKit

enum PassageTap {
  static let settle: Duration = .milliseconds(350)
}

struct CommentsEntry: Identifiable {
  let id = UUID()
  var path: [CommentRoute] = []
  var notice: String?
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
  let onFound: (PassageSelection) -> Void
  @State private var asking = false
  @State private var phrase = ""
  @State private var message: String?

  var body: some View {
    Button {
      asking = true
    } label: {
      Label(CommentText.commentOnPhrase, systemImage: "text.quote").foregroundStyle(Paper.action)
    }
    .alert(CommentText.commentOnPhrase, isPresented: $asking) {
      TextField(CommentText.phrase, text: $phrase)
        .textInputAutocapitalization(.never)
      Button(PhoneText.cancel, role: .cancel) {}
      Button(CommentText.comment) { Task { await find() } }
    }
    if let message {
      Text(message).font(.footnote).foregroundStyle(Paper.dangerInk)
    }
  }

  private func find() async {
    message = nil
    switch await passages.find(phrase) {
    case .success(let selection):
      phrase = ""
      onFound(selection)
    case .failure(let failure):
      let text =
        switch failure {
        case .missing: CommentText.phraseMissing
        case .ambiguous: CommentText.phraseAmbiguous
        case .unreadable: CommentText.textUnreadable
        }
      message = text
      UIAccessibility.post(notification: .announcement, argument: text)
    }
  }
}

struct PassageComposeView: View {
  let model: ArtifactCommentsModel
  let selection: PassageSelection
  let onPosted: () -> Void
  let onDocument: () -> Void
  @State private var refusal: String?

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
    .navigationTitle(CommentText.commentOnPassage)
    .navigationBarTitleDisplayMode(.inline)
    .safeAreaInset(edge: .bottom, spacing: 0) {
      VStack(alignment: .leading, spacing: 8) {
        if model.mayComment {
          CommentComposerView(
            composer: composer, placeholder: CommentText.commentPlaceholder,
            focusesOnOpen: true)
          if composer.passageRefused {
            Button(CommentText.useDocument) {
              switch model.moveToDocument(composer) {
              case .merged: onDocument()
              case .busy: refusal = CommentText.documentBusy
              case .tooManyMentions: refusal = CommentText.tooManyToJoin
              case .mentionsConflict: refusal = CommentText.mentionsConflict
              }
            }
            .buttonStyle(.bordered)
            if let refusal { Text(refusal).font(.footnote).foregroundStyle(Paper.warnInk) }
          }
        } else {
          ClosedComposerView(composer: composer, explain: model.listing?.mayComment == false)
        }
      }
      .padding(12)
      .background(Paper.surface)
    }
    .onChange(of: composer.postedCount) { _, _ in onPosted() }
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
