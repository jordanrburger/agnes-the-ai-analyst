import AgnesCore
import SwiftUI

struct ConversationScreen: View {
  @Environment(AppModel.self) private var app
  let route: AgentRoute
  let api: AgnesAPI
  let onRead: (String, Int) -> Void

  @State private var mainSessionID: String?
  @State private var topics: [AgentThreadRow] = []
  @State private var topicsAvailable = true
  @State private var model: ConversationModel?
  @State private var error: String?
  @State private var askingTitle = false
  @State private var newTitle = ""
  @State private var topicError: String?
  @State private var carriedDraft: String?

  var body: some View {
    Group {
      if let model {
        ConversationView(
          model: model, wayForward: wayForward,
          focusRequestID: model.sessionID == (route.threadID ?? mainSessionID) ? route.requestID : nil,
          onFocusMissing: { app.sayCardUnavailable() })
          .id(model.sessionID)
          .environment(\.chat, ChatEnvironment(api: api, sessionID: model.sessionID))
      } else if let error, ServerText.isCalm(error) {
        LoadFailure(message: error) { Task { await load() } }
          .frame(maxWidth: .infinity, maxHeight: .infinity)
      } else if let error {
        VStack(spacing: 12) {
          Text(error)
            .foregroundStyle(Paper.dangerInk)
            .multilineTextAlignment(.center)
          Button(PhoneText.retry) { Task { await load() } }
        }
        .padding()
        .frame(maxWidth: .infinity, maxHeight: .infinity)
      } else {
        ProgressView()
          .frame(maxWidth: .infinity, maxHeight: .infinity)
      }
    }
    .background(Paper.canvas)
    .opensArtifactLinksInApp()
    .navigationBarTitleDisplayMode(.inline)
    .toolbar {
      ToolbarItem(placement: .principal) { titleMenu }
    }
    .alert(PhoneText.newTopic, isPresented: $askingTitle) {
      TextField(PhoneText.topicTitlePrompt, text: $newTitle)
      Button(PhoneText.create) { Task { await createTopic() } }
      Button(PhoneText.cancel, role: .cancel) {
        newTitle = ""
        carriedDraft = nil
      }
    }
    .alert(
      topicError ?? "", isPresented: Binding(get: { topicError != nil }, set: { if !$0 { topicError = nil } })
    ) {
      Button("OK", role: .cancel) {}
    }
    .task { await load() }
    .onServerReturn {
      if let model { model.serverReturned() } else if error != nil { Task { await load() } }
    }
  }

  private var wayForward: ReadOnlyWayForward {
    if topicsAvailable, mainSessionID != nil {
      return .newTopic {
        carriedDraft = ConversationModel.draftToCarry(from: model, to: .newTopic)
        newTitle = ""
        askingTitle = true
      }
    }
    return .topicsOff
  }

  private var selectedTitle: String {
    guard let model, model.sessionID != mainSessionID else { return PhoneText.mainConversation }
    return topics.first { $0.sessionID == model.sessionID }?.displayTitle ?? PhoneText.mainConversation
  }

  private var anyTopicUnread: Bool {
    topics.contains { $0.unread && $0.sessionID != model?.sessionID }
  }

  @ViewBuilder
  private var titleMenu: some View {
    let label = VStack(spacing: 0) {
      Text(route.name)
        .font(.headline)
        .foregroundStyle(Paper.text)
      if topicsAvailable {
        HStack(spacing: 4) {
          Text(selectedTitle)
          Image(systemName: "chevron.down")
            .imageScale(.small)
          if anyTopicUnread {
            Circle().fill(Paper.action).frame(width: 6, height: 6)
          }
        }
        .font(.caption)
        .foregroundStyle(Paper.textSecondary)
      }
    }
    .lineLimit(1)
    if topicsAvailable, mainSessionID != nil {
      Menu {
        Button {
          select(sessionID: mainSessionID, drafts: app.drafts(for: api))
        } label: {
          threadLabel(PhoneText.mainConversation, selected: model?.sessionID == mainSessionID, unread: false)
        }
        if !topics.isEmpty {
          Section {
            ForEach(topics) { topic in
              Button {
                select(sessionID: topic.sessionID, drafts: app.drafts(for: api))
              } label: {
                threadLabel(topic.displayTitle, selected: model?.sessionID == topic.sessionID, unread: topic.unread)
              }
            }
          }
        }
        Section {
          Button {
            carriedDraft = ConversationModel.draftToCarry(from: model, to: .newTopic)
            newTitle = ""
            askingTitle = true
          } label: {
            Label(PhoneText.newTopicEllipsis, systemImage: "plus")
          }
        }
      } label: {
        label
      }
      .accessibilityLabel(PhoneText.topicsMenu)
      .accessibilityValue("\(route.name), \(selectedTitle)\(anyTopicUnread ? ", \(PhoneText.unread)" : "")")
    } else {
      label
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
  }

  private func threadLabel(_ title: String, selected: Bool, unread: Bool) -> some View {
    let suffix = unread ? " •" : ""
    return Label(title + suffix, systemImage: selected ? "checkmark" : (unread ? "circle.fill" : "bubble.left"))
      .accessibilityValue(unread ? PhoneText.unread : "")
  }

  private func load() async {
    guard let drafts = app.drafts(for: api) else { return }
    error = nil
    do {
      let mainID = try await api.ensureConversation(agentSlug: route.slug)
      mainSessionID = mainID
      await refreshTopics()
      guard !Task.isCancelled, app.drafts === drafts else { return }
      if model == nil {
        select(sessionID: route.threadID ?? mainID, drafts: drafts)
      }
    } catch APIError.unauthorized {
      app.expire(rejecting: api)
    } catch let apiError as APIError {
      guard !Task.isCancelled else { return }
      error = apiError.userMessage
    } catch {
      guard !Task.isCancelled else { return }
      self.error = APIError.transport(error.localizedDescription).userMessage
    }
  }

  private func refreshTopics() async {
    do {
      topics = try await api.threads(agentSlug: route.slug).filter { !$0.isMain && !$0.isClosed }
      topicsAvailable = true
    } catch APIError.topicsDisabled {
      topics = []
      topicsAvailable = false
    } catch APIError.unauthorized {
      app.expire(rejecting: api)
    } catch {
      topics = topics
    }
  }

  private func select(sessionID: String?, drafts: DraftStore?) {
    guard let drafts, let sessionID, sessionID != model?.sessionID else { return }
    model?.suspend()
    let target: AgentThreadTarget = sessionID == mainSessionID ? .main(agentSlug: route.slug) : .topic(topicID: sessionID)
    let expire = { [app, api] in app.expire(rejecting: api) }
    let onRead = onRead
    let setVisible = app.visibilityReporter()
    model = ConversationModel(
      sessionID: sessionID, readTarget: target, api: api,
      onUnauthorized: { expire() },
      onRead: { session, seq in
        onRead(session, seq)
        Task { @MainActor in
          if let index = topics.firstIndex(where: { $0.sessionID == session }) {
            topics[index].unread = false
          }
        }
      },
      onVisibilityChange: { session, visible in setVisible(session, visible) },
      drafts: drafts, serverAway: { [app] in app.servers.isAway(app.session?.origin) })
  }

  private func createTopic() async {
    let title = newTitle.trimmingCharacters(in: .whitespacesAndNewlines)
    let carried = carriedDraft
    let source = model?.sessionID
    newTitle = ""
    carriedDraft = nil
    guard !title.isEmpty, let drafts = app.drafts(for: api) else { return }
    do {
      let topic = try await api.createTopic(agentSlug: route.slug, title: title)
      guard app.drafts === drafts else { return }
      await refreshTopics()
      guard app.drafts === drafts else { return }
      if !topics.contains(where: { $0.sessionID == topic.sessionID }) { topics.insert(topic, at: 0) }
      select(sessionID: topic.sessionID, drafts: drafts)
      if model?.sessionID == topic.sessionID {
        model?.adoptDraft(carried)
        if let carried, let source { drafts.clear(source, ifStill: carried) }
      }
    } catch APIError.unauthorized {
      app.expire(rejecting: api)
    } catch APIError.topicsDisabled {
      guard app.drafts === drafts else { return }
      topicsAvailable = false
      topicError = APIError.topicsDisabled.userMessage
    } catch let apiError as APIError {
      guard app.drafts === drafts else { return }
      topicError = apiError.userMessage
    } catch {
      guard app.drafts === drafts else { return }
      topicError = APIError.transport(error.localizedDescription).userMessage
    }
  }
}
