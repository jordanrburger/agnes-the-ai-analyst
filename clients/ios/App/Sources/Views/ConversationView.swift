import AgnesCore
import SwiftUI

enum ReadOnlyWayForward {
  case newTopic(() -> Void)
  case topicsOff
}

struct ConversationView: View {
  @Bindable var model: ConversationModel
  var wayForward: ReadOnlyWayForward?
  @Environment(\.scenePhase) private var scenePhase
  @FocusState private var composerFocused: Bool
  @State private var atBottom = true
  @State private var sentinelY: CGFloat = 0
  @State private var viewportHeight: CGFloat = 0
  @State private var place = TranscriptPlace()
  @State private var restoring: TranscriptPlace.Target?

  var body: some View {
    VStack(spacing: 0) {
      if let readOnly = model.readOnly {
        ReadOnlyNotice(text: readOnly, wayForward: wayForward)
        if let error = model.loadError {
          HStack(spacing: 8) {
            Text(error)
              .font(.footnote)
              .foregroundStyle(Paper.dangerInk)
              .frame(maxWidth: .infinity, alignment: .leading)
            Button(PhoneText.retry) { model.retry() }
              .font(.footnote.weight(.semibold))
          }
          .readableWidth()
          .padding(.horizontal, 16)
          .padding(.vertical, 8)
          .background(Paper.dangerBackground)
          .accessibilityElement(children: .combine)
        }
      } else {
        ConnectionBanner(model: model)
      }
      ScrollViewReader { proxy in
        ScrollView {
          LazyVStack(alignment: .leading, spacing: 14) {
            if model.nextCursor != nil {
              Button {
                Task { await loadEarlier(proxy: proxy) }
              } label: {
                HStack {
                  Spacer()
                  if model.loadingEarlier { ProgressView() } else { Text(PhoneText.loadEarlier) }
                  Spacer()
                }
              }
              .font(.footnote)
              .padding(.vertical, 6)
              .onAppear {
                guard restoring == nil else { return }
                Task { await loadEarlier(proxy: proxy) }
              }
            }
            ForEach(ToolSteps.blocks(from: model.items)) { block in
              TranscriptBlockView(block: block, model: model)
                .id(block.id)
                .onGeometryChange(for: CGRect.self) { $0.frame(in: .named(Self.scrollSpace)) } action: {
                  place.record(block.id, $0)
                }
                .onDisappear { place.record(block.id, nil) }
            }
            if let turnNotice = model.turnNotice {
              Text(turnNotice)
                .font(.footnote)
                .foregroundStyle(Paper.warnInk)
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 10).fill(Paper.warnBackground))
                .readableWidth()
            }
            if model.awaitsOutput || (model.turnRunning && model.activity != nil) {
              HStack(spacing: 8) {
                ProgressView()
                Text(model.activityLabel)
                  .font(.footnote)
                  .foregroundStyle(Paper.textMuted)
              }
              .accessibilityElement(children: .combine)
              .readableWidth()
            }
            Color.clear
              .frame(height: 1)
              .id(Self.bottomID)
              .background(
                GeometryReader { geometry in
                  Color.clear.preference(
                    key: BottomEdgeKey.self, value: geometry.frame(in: .named(Self.scrollSpace)).minY)
                })
          }
          .padding(.horizontal, 16)
          .padding(.vertical, 12)
        }
        .coordinateSpace(name: Self.scrollSpace)
        .background(
          GeometryReader { geometry in
            Color.clear
              .onAppear { viewportHeight = geometry.size.height }
              .onChange(of: geometry.size.height) { _, height in
                viewportHeight = height
                updateAtBottom()
              }
              .onChange(of: geometry.size.width) { old, _ in
                if old > 0 { Task { await keepPlace(proxy: proxy) } }
              }
          })
        .onPreferenceChange(BottomEdgeKey.self) { value in
          sentinelY = value
          updateAtBottom()
        }
        .defaultScrollAnchor(restoring == nil ? .bottom : nil)
        .scrollDismissesKeyboard(.interactively)
        .overlay {
          if !model.loaded, model.loadError == nil { ProgressView() }
        }
        .onChange(of: tailKey) { _, _ in
          guard !model.loadingEarlier, atBottom else { return }
          withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(Self.bottomID, anchor: .bottom) }
        }
        .onChange(of: model.sendCount) { _, _ in
          withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(Self.bottomID, anchor: .bottom) }
        }
        .overlay(alignment: .bottom) {
          if !atBottom, model.loaded {
            JumpToLatestButton(working: model.turnRunning) {
              withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(Self.bottomID, anchor: .bottom) }
            }
            .padding(.bottom, 8)
            .transition(.opacity)
          }
        }
      }
      if !model.conversationArtifacts.isEmpty {
        ConversationArtifactsStrip(artifacts: model.conversationArtifacts)
          .readableWidth()
          .background(Paper.surfaceMuted)
      }
      ComposerView(model: model, focused: $composerFocused)
    }
    .background(Paper.canvas)
    .sensoryFeedback(.impact(weight: .light), trigger: model.sendCount)
    .sensoryFeedback(.success, trigger: model.finishCount)
    .onAppear {
      model.activate()
      model.setVisible(scenePhase == .active)
    }
    .onDisappear {
      model.setVisible(false)
      model.suspend()
    }
    .onChange(of: scenePhase) { _, phase in
      model.setVisible(phase == .active)
      switch phase {
      case .active: model.activate()
      case .background: model.suspend()
      default: break
      }
    }
  }

  private static let bottomID = "transcript-bottom"
  private static let scrollSpace = "transcript-scroll"
  private static let bottomSlack: CGFloat = 24

  private func updateAtBottom() {
    guard restoring == nil else { return }
    let value = viewportHeight > 0 && sentinelY <= viewportHeight + Self.bottomSlack
    if value != atBottom { atBottom = value }
    place.record(atBottom: value, height: viewportHeight)
    model.setNewestVisible(value)
  }

  private func keepPlace(proxy: ScrollViewProxy) async {
    guard let target = place.hold() else { return }
    restoring = target
    if target == .bottom { atBottom = true }
    for pass in 0..<10 {
      try? await Task.sleep(for: .milliseconds(100))
      if pass == 0, let first = ToolSteps.blocks(from: model.items).first?.id {
        proxy.scrollTo(first, anchor: .top)
        continue
      }
      switch target {
      case .bottom:
        if pass < 6, let last = ToolSteps.blocks(from: model.items).last?.id {
          proxy.scrollTo(last, anchor: .bottom)
        } else {
          proxy.scrollTo(Self.bottomID, anchor: .bottom)
        }
      case .block(let id, let fraction):
        proxy.scrollTo(id, anchor: UnitPoint(x: 0.5, y: fraction))
      }
    }
    restoring = nil
    if target == .bottom {
      proxy.scrollTo(Self.bottomID, anchor: .bottom)
      place.record(atBottom: true, height: viewportHeight)
    } else {
      updateAtBottom()
    }
    place.release()
  }

  private var tailKey: String {
    guard let last = model.items.last else { return "empty" }
    return "\(last.id)-\(last.revision)-\(last.text.count)-\(model.awaitsOutput)-\(model.activityLabel)-\(model.turnNotice ?? "")"
  }

  private func loadEarlier(proxy: ScrollViewProxy) async {
    let anchor = ToolSteps.blocks(from: model.items).first?.id
    guard !model.loadingEarlier, model.nextCursor != nil else { return }
    await model.loadEarlier()
    if let anchor { proxy.scrollTo(anchor, anchor: .top) }
  }
}

@MainActor
final class TranscriptPlace {
  enum Target: Equatable {
    case bottom
    case block(String, fraction: CGFloat)
  }

  private var frames: [String: CGRect] = [:]
  private var lastAtBottom = Date()
  private var atBottom = true
  private var height: CGFloat = 0
  private var settled: Target? = .bottom
  private var held = false
  private var settling: Task<Void, Never>?

  func record(_ id: String, _ frame: CGRect?) {
    frames[id] = frame
    settleSoon()
  }

  func record(atBottom: Bool, height: CGFloat) {
    if atBottom || self.atBottom { lastAtBottom = Date() }
    self.atBottom = atBottom
    self.height = height
    settleSoon()
  }

  func hold() -> Target? {
    guard !held, let settled else { return nil }
    held = true
    settling?.cancel()
    settling = nil
    return settled
  }

  func release() {
    held = false
    settleSoon()
  }

  static func target(frames: [String: CGRect], atBottom: Bool, height: CGFloat) -> Target? {
    if atBottom { return .bottom }
    let shown = frames.filter { $0.value.maxY > 0 && $0.value.minY < height }
    guard
      let top = shown.max(by: { overlap($0.value, height) < overlap($1.value, height) })
    else { return nil }
    let room = height - top.value.height
    guard abs(room) > 1 else { return .block(top.key, fraction: 0) }
    return .block(top.key, fraction: min(max(top.value.minY / room, 0), 1))
  }

  private static func overlap(_ frame: CGRect, _ height: CGFloat) -> CGFloat {
    min(frame.maxY, height) - max(frame.minY, 0)
  }

  private func settleSoon() {
    guard !held, settling == nil else { return }
    settling = Task {
      try? await Task.sleep(for: .milliseconds(250))
      guard !Task.isCancelled else { return }
      settling = nil
      let following = atBottom || Date().timeIntervalSince(lastAtBottom) < 1
      settled = Self.target(frames: frames, atBottom: following, height: height)
    }
  }
}

private struct BottomEdgeKey: PreferenceKey {
  static let defaultValue = CGFloat.infinity

  static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
    value = min(value, nextValue())
  }
}

struct JumpToLatestButton: View {
  let working: Bool
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Label {
        Text(ChatText.latest)
      } icon: {
        Image(systemName: "arrow.down")
          .symbolEffect(.pulse, isActive: working)
      }
      .font(.footnote.weight(.semibold))
      .foregroundStyle(Paper.text)
      .padding(.horizontal, 14)
      .padding(.vertical, 8)
      .background(Capsule().fill(Paper.surface))
      .overlay(Capsule().stroke(Paper.border))
      .shadow(color: Paper.text.opacity(0.12), radius: 6, y: 2)
    }
    .buttonStyle(.plain)
    .accessibilityHint(ChatText.latestHint)
  }
}

struct ReadOnlyNotice: View {
  let text: String
  let wayForward: ReadOnlyWayForward?

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(text)
        .font(.footnote)
        .foregroundStyle(Paper.warnInk)
        .frame(maxWidth: .infinity, alignment: .leading)
      switch wayForward {
      case .newTopic(let start):
        Button(PhoneText.newTopicEllipsis, action: start)
          .font(.footnote.weight(.semibold))
      case .topicsOff:
        Text(PhoneText.topicsOffNoWayForward)
          .font(.footnote)
          .foregroundStyle(Paper.warnInk)
      case nil:
        EmptyView()
      }
    }
    .readableWidth()
    .padding(.horizontal, 16)
    .padding(.vertical, 8)
    .background(Paper.warnBackground)
    .accessibilityElement(children: .contain)
  }
}

struct ConnectionBanner: View {
  let model: ConversationModel

  var body: some View {
    if let content {
      HStack(spacing: 8) {
        Text(content.text)
          .font(.footnote)
          .foregroundStyle(content.ink)
          .frame(maxWidth: .infinity, alignment: .leading)
        if content.retry {
          Button(PhoneText.retry) { model.retry() }
            .font(.footnote.weight(.semibold))
        }
      }
      .readableWidth()
      .padding(.horizontal, 16)
      .padding(.vertical, 8)
      .background(content.background)
      .accessibilityElement(children: .combine)
    }
  }

  private var content: (text: String, ink: Color, background: Color, retry: Bool)? {
    switch model.connection {
    case .reconnecting: return (PhoneText.reconnecting, Paper.warnInk, Paper.warnBackground, false)
    case .offline: return (PhoneText.offline, Paper.warnInk, Paper.warnBackground, true)
    case .closed(let message): return (message, Paper.dangerInk, Paper.dangerBackground, true)
    default:
      if let error = model.loadError { return (error, Paper.dangerInk, Paper.dangerBackground, true) }
      return nil
    }
  }
}

struct ComposerView: View {
  @Bindable var model: ConversationModel
  var focused: FocusState<Bool>.Binding

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      if let notice = model.notice {
        Text(notice)
          .font(.footnote)
          .foregroundStyle(Paper.warnInk)
      }
      HStack(alignment: .bottom, spacing: 8) {
        TextField(PhoneText.composerPlaceholder, text: $model.draft, axis: .vertical)
          .lineLimit(1...6)
          .focused(focused)
          .padding(.horizontal, 12)
          .padding(.vertical, 9)
          .background(RoundedRectangle(cornerRadius: 18).fill(Paper.surface))
          .overlay(RoundedRectangle(cornerRadius: 18).stroke(Paper.border))
          .foregroundStyle(Paper.text)
          .disabled(model.readOnly != nil)
        if model.turnRunning {
          Button {
            model.stop()
          } label: {
            Image(systemName: "stop.circle.fill")
              .font(.system(size: 32))
              .foregroundStyle(Paper.dangerInk)
          }
          .accessibilityLabel(PhoneText.stop)
        } else {
          Button {
            model.send()
          } label: {
            Image(systemName: "arrow.up.circle.fill")
              .font(.system(size: 32))
              .foregroundStyle(model.canSend ? Paper.actionFill : Paper.textMuted)
          }
          .disabled(!model.canSend)
          .accessibilityLabel(PhoneText.send)
        }
      }
    }
    .readableWidth()
    .padding(.horizontal, 12)
    .padding(.vertical, 8)
    .background(Paper.surfaceMuted)
  }
}
