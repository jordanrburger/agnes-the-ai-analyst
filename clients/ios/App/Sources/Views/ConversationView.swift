import AgnesCore
import SwiftUI

enum ReadOnlyWayForward {
  case newTopic(() -> Void)
  case topicsOff
}

struct ConversationView: View {
  @Bindable var model: ConversationModel
  var wayForward: ReadOnlyWayForward?
  var focusRequestID: String? = nil
  var onFocusMissing: () -> Void = {}
  @State private var focusedRequestID: String?
  @State private var searchedRequestID: String?
  @Environment(\.scenePhase) private var scenePhase
  @FocusState private var composerFocused: Bool
  @State private var atBottom = true
  @State private var sentinelY: CGFloat = 0
  @State private var viewportHeight: CGFloat = 0
  @State private var place = TranscriptPlace()
  @State private var restoring: TranscriptPlace.Target?
  @State private var restoreTask: Task<Void, Never>?
  @State private var rewinding = false
  @State private var readingInset: CGFloat = 0
  @Environment(\.horizontalSizeClass) private var sizeClass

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
                place.loaderShown = true
                guard !rewinding else { return }
                Task { await loadEarlier(proxy: proxy) }
              }
              .onDisappear { place.loaderShown = false }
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
          .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { _ in follow(proxy: proxy) }
        }
        .coordinateSpace(name: Self.scrollSpace)
        .background(
          GeometryReader { geometry in
            Color.clear
              .onAppear { viewportHeight = geometry.size.height }
              .onChange(of: geometry.size.height) { _, height in
                viewportHeight = height
                follow(proxy: proxy)
                revealFocus(proxy: proxy)
                updateAtBottom()
              }
              .onChange(of: geometry.size.width) { old, _ in
                if old > 0 { widthChanged(proxy: proxy) }
              }
          })
        .onPreferenceChange(BottomEdgeKey.self) { value in
          sentinelY = value
          updateAtBottom()
        }
        .modifier(TranscriptAnchor())
        .opacity(rewinding ? 0 : 1)
        .onUserScroll { active in
          place.userScroll(active)
          if active, !place.blank { cancelRestore() }
          updateAtBottom()
        }
        .scrollDismissesKeyboard(.interactively)
        .overlay {
          if !model.loaded, model.loadError == nil { ProgressView() }
        }
        .onChange(of: tailKey) { _, _ in
          guard !model.loadingEarlier else { return }
          follow(proxy: proxy)
        }
        .onChange(of: focusBlockID, initial: true) { _, block in
          focusCard(block, proxy: proxy)
        }
        .task(id: focusRequestID) {
          guard let focusRequestID, focusRequestID != searchedRequestID else { return }
          let result = await model.locateCard(focusRequestID)
          guard !Task.isCancelled, result != .unknown else { return }
          searchedRequestID = focusRequestID
          if result == .missing { onFocusMissing() }
        }
        .onChange(of: model.sendCount) { _, _ in
          scrollToBottom(proxy: proxy)
        }
        .overlay(alignment: .bottom) {
          if !atBottom, model.loaded {
            JumpToLatestButton(working: model.turnRunning) {
              scrollToBottom(proxy: proxy)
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
    .environment(\.readingInset, readingInset)
    .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width in
      readingInset = ReadingColumn.inset(width: width - 32, regular: sizeClass == .regular)
    }
    .sensoryFeedback(.impact(weight: .light), trigger: model.sendCount)
    .sensoryFeedback(.success, trigger: model.finishCount)
    .onAppear {
      model.activate()
      model.setVisible(scenePhase == .active)
    }
    .onDisappear {
      place.moves += 1
      cancelRestore()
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
    let value = viewportHeight > 0 && sentinelY <= viewportHeight + Self.bottomSlack && sentinelY >= 0
    if value != atBottom { atBottom = value }
    place.record(atBottom: value, height: viewportHeight)
    model.setNewestVisible(value)
  }

  private func follow(proxy: ScrollViewProxy) {
    guard restoring == nil, place.follows else { return }
    proxy.scrollTo(Self.bottomID, anchor: .bottom)
  }

  private var focusBlockID: String? {
    guard let focusRequestID, focusRequestID != focusedRequestID else { return nil }
    return ToolSteps.blocks(from: model.items).first { block in
      if case .item(let item) = block { return item.card?.requestID == focusRequestID }
      return false
    }?.id
  }

  private func focusCard(_ block: String?, proxy: ScrollViewProxy) {
    guard let block else { return }
    focusedRequestID = focusRequestID
    place.moves += 1
    place.focus(block)
    guard #available(iOS 18.0, *) else {
      proxy.scrollTo(block, anchor: .center)
      return
    }
    beginRestore(place.hold(.block(block, fraction: 0.5)), proxy: proxy)
  }

  private func revealFocus(proxy: ScrollViewProxy) {
    guard restoring == nil, let focused = place.visibleFocus else { return }
    proxy.scrollTo(focused)
  }

  private func widthChanged(proxy: ScrollViewProxy) {
    guard #available(iOS 18.0, *) else { return }
    guard let target = place.hold() else { return }
    beginRestore(target, proxy: proxy)
  }

  private func scrollToBottom(proxy: ScrollViewProxy) {
    place.moves += 1
    place.followBottom()
    guard restoring != nil else {
      proxy.scrollTo(Self.bottomID, anchor: .bottom)
      return
    }
    beginRestore(place.hold(.bottom), proxy: proxy)
  }

  private func beginRestore(_ target: TranscriptPlace.Target, proxy: ScrollViewProxy) {
    restoreTask?.cancel()
    restoring = target
    rewinding = false
    model.setNewestVisible(false)
    if target == .bottom { atBottom = true }
    restoreTask = Task { await restore(target, proxy: proxy) }
  }

  private func restore(_ target: TranscriptPlace.Target, proxy: ScrollViewProxy) async {
    for _ in 0..<10 {
      try? await Task.sleep(for: .milliseconds(100))
      guard !Task.isCancelled else { return }
      await restoreOnce(target, proxy: proxy)
      guard !Task.isCancelled else { return }
    }
    if target == .bottom {
      proxy.scrollTo(Self.bottomID, anchor: .bottom)
      try? await Task.sleep(for: .milliseconds(150))
      guard !Task.isCancelled else { return }
      if place.blank { await restoreOnce(target, proxy: proxy) }
      guard !Task.isCancelled else { return }
    }
    endRestore()
    updateAtBottom()
    if target == .bottom {
      atBottom = true
      place.record(atBottom: true, height: viewportHeight)
    }
    if place.loaderShown { await loadEarlier(proxy: proxy, unlessMovedSince: place.moves) }
  }

  private func restoreOnce(_ target: TranscriptPlace.Target, proxy: ScrollViewProxy) async {
    let blocks = ToolSteps.blocks(from: model.items)
    if place.blank, let first = blocks.first?.id {
      rewinding = true
      proxy.scrollTo(first, anchor: .top)
      try? await Task.sleep(for: .milliseconds(100))
      guard !Task.isCancelled else { return }
    }
    switch target {
    case .bottom:
      if let last = blocks.last?.id { proxy.scrollTo(last, anchor: .bottom) }
    case .block(let id, let fraction):
      proxy.scrollTo(id, anchor: UnitPoint(x: 0.5, y: fraction))
    }
    if rewinding {
      try? await Task.sleep(for: .milliseconds(100))
      guard !Task.isCancelled else { return }
      rewinding = false
    }
  }

  private func cancelRestore() {
    guard restoring != nil else { return }
    restoreTask?.cancel()
    endRestore()
    updateAtBottom()
  }

  private func endRestore() {
    restoreTask = nil
    restoring = nil
    rewinding = false
    place.release()
  }

  private var tailKey: String {
    guard let last = model.items.last else { return "empty" }
    return "\(last.id)-\(last.revision)-\(last.text.count)-\(model.awaitsOutput)-\(model.activityLabel)-\(model.turnNotice ?? "")"
  }

  private func loadEarlier(proxy: ScrollViewProxy, unlessMovedSince moves: Int? = nil) async {
    let anchor = ToolSteps.blocks(from: model.items).first?.id
    guard !model.loadingEarlier, model.nextCursor != nil else { return }
    await model.loadEarlier()
    if let moves, moves != place.moves || Task.isCancelled { return }
    if let anchor { proxy.scrollTo(anchor, anchor: .top) }
  }
}

@MainActor
final class TranscriptPlace {
  enum Target: Equatable {
    case bottom
    case block(String, fraction: CGFloat)
  }

  static let grace: TimeInterval = 1

  private var frames: [String: CGRect] = [:]
  private var lastAtBottom = Date()
  private var atBottom = true
  private var height: CGFloat = 0
  private(set) var settled: Target? = .bottom
  private var held: Target?
  private var settling: Task<Void, Never>?
  private var interacting = false
  private var leftByUser = false
  private(set) var focused: String?
  var loaderShown = false
  var moves = 0

  var blank: Bool {
    height > 0 && !frames.values.contains { $0.maxY > 0 && $0.minY < height }
  }

  func record(_ id: String, _ frame: CGRect?) {
    frames[id] = frame
    if interacting, held == nil { settle() }
    settleSoon()
  }

  func record(atBottom: Bool, height: CGFloat) {
    if atBottom { focused = nil }
    if interacting {
      leftByUser = !atBottom
    } else if atBottom {
      leftByUser = false
    }
    if atBottom || self.atBottom { lastAtBottom = Date() }
    self.atBottom = atBottom
    self.height = height
    if leftByUser, settled == .bottom, held == nil { settle() }
    settleSoon()
  }

  func userScroll(_ active: Bool) {
    interacting = active
    if active {
      moves += 1
      if focused != nil { leftByUser = true }
      focused = nil
    }
    settling?.cancel()
    settling = nil
    settleSoon()
  }

  var follows: Bool {
    guard #available(iOS 18.0, *) else { return atBottom }
    return !interacting && !leftByUser && focused == nil
  }

  var visibleFocus: String? {
    guard let focused, let frame = frames[focused], frame.maxY > 0, frame.minY < height else { return nil }
    return focused
  }

  func focus(_ id: String) {
    focused = id
  }

  func followBottom() {
    leftByUser = false
    interacting = false
    focused = nil
  }

  func hold() -> Target? {
    if let held { return held }
    settling?.cancel()
    settling = nil
    if leftByUser, settled == .bottom { settle() }
    held = settled
    return held
  }

  func hold(_ target: Target) -> Target {
    _ = hold()
    held = target
    return target
  }

  func release() {
    held = nil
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

  func settle(now: Date = Date()) {
    let left = leftByUser || focused != nil ? 0 : Self.grace - now.timeIntervalSince(lastAtBottom)
    settled = Self.target(frames: frames, atBottom: atBottom || left > 0, height: height)
    if !atBottom, left > 0 { settleSoon(after: left) }
  }

  private func settleSoon(after delay: TimeInterval = 0.25) {
    guard held == nil, settling == nil else { return }
    settling = Task {
      try? await Task.sleep(for: .seconds(delay))
      guard !Task.isCancelled else { return }
      settling = nil
      settle()
    }
  }
}

private struct TranscriptAnchor: ViewModifier {
  func body(content: Content) -> some View {
    if #available(iOS 18.0, *) {
      content
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .defaultScrollAnchor(.bottom, for: .alignment)
    } else {
      content.defaultScrollAnchor(.bottom)
    }
  }
}

private struct UserScroll: ViewModifier {
  let action: (Bool) -> Void

  func body(content: Content) -> some View {
    if #available(iOS 18.0, *) {
      content.onScrollPhaseChange { _, phase in
        switch phase {
        case .interacting, .animating: action(true)
        case .idle: action(false)
        default: break
        }
      }
    } else {
      content
    }
  }
}

extension View {
  fileprivate func onUserScroll(_ action: @escaping (Bool) -> Void) -> some View {
    modifier(UserScroll(action: action))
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
  @Environment(AppModel.self) private var app
  let model: ConversationModel

  var body: some View {
    if let content {
      HStack(spacing: 8) {
        if outage != nil, !content.retry {
          ProgressView().controlSize(.small).accessibilityHidden(true)
        }
        Text(content.text)
          .font(.footnote)
          .foregroundStyle(content.ink)
          .frame(maxWidth: .infinity, alignment: .leading)
        if content.retry {
          Button(PhoneText.retry) {
            if let origin = app.session?.origin { app.servers.tryAgain(origin) }
            model.retry()
          }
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

  private var outage: ServerOutage? {
    away ? model.patience.outage ?? app.servers.outage(app.session?.origin) : nil
  }

  private var away: Bool {
    switch model.connection {
    case .connected, .closed: false
    case .idle, .connecting, .reconnecting, .offline: true
    }
  }

  private var content: (text: String, ink: Color, background: Color, retry: Bool)? {
    if let outage {
      return (ServerText.text(outage), Paper.textSecondary, Paper.surfaceSunken, outage.slow)
    }
    switch model.connection {
    case .reconnecting: return (PhoneText.reconnecting, Paper.warnInk, Paper.warnBackground, false)
    case .offline: return (PhoneText.offline, Paper.warnInk, Paper.warnBackground, true)
    case .closed(let message): return (message, Paper.dangerInk, Paper.dangerBackground, true)
    default:
      if let error = model.loadError {
        return ServerText.isCalm(error)
          ? (error, Paper.textSecondary, Paper.surfaceSunken, true)
          : (error, Paper.dangerInk, Paper.dangerBackground, true)
      }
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
        DictationButton(text: $model.draft)
          .disabled(model.readOnly != nil)
          .id(ObjectIdentifier(model))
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
