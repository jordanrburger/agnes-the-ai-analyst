import AVFoundation
import SwiftUI
import UIKit

struct DictationButton: View {
  @Binding var text: String
  @State private var session = DictationSession(platform: SystemDictationPlatform(), settings: .shared)
  @Environment(\.scenePhase) private var scenePhase
  @Environment(AppModel.self) private var app

  var body: some View {
    Button(action: toggle) { label }
      .accessibilityLabel(session.isListening ? DictationText.stopDictating : DictationText.dictate)
      .accessibilityValue(progressDescription)
      .popover(isPresented: noticeShown, arrowEdge: .bottom) { noticeView }
      .confirmationDialog(
        consentLanguage.map(DictationText.serverTitle) ?? "", isPresented: consentShown, titleVisibility: .visible,
        presenting: consentLanguage
      ) { language in
        Button(DictationText.useServer) { session.answerServerConsent(true) }
        Button(DictationText.keepTyping, role: .cancel) { session.answerServerConsent(false) }
      } message: { language in
        Text(DictationText.serverMessage(language))
      }
      .onChange(of: text) { _, value in session.fieldChanged(value) }
      .onChange(of: scenePhase) { _, phase in
        if phase == .background { session.stop(.background) }
      }
      .onChange(of: app.session?.tokenID) { _, _ in session.stop(.accountChange) }
      .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.interruptionNotification)) { note in
        let raw = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
        if raw.flatMap(AVAudioSession.InterruptionType.init(rawValue:)) == .began { session.stop(.interruption) }
      }
      .onDisappear { session.stop(.leftScreen) }
  }

  private func toggle() {
    let binding = $text
    session.toggle(read: { binding.wrappedValue }, write: { binding.wrappedValue = $0 })
  }

  @ViewBuilder private var label: some View {
    ZStack {
      switch session.phase {
      case .installing(_, let fraction):
        Circle().stroke(Paper.border, lineWidth: 3)
        Circle()
          .trim(from: 0, to: fraction)
          .stroke(Paper.action, style: StrokeStyle(lineWidth: 3, lineCap: .round))
          .rotationEffect(.degrees(-90))
        Image(systemName: "arrow.down")
          .font(.system(size: 13, weight: .semibold))
          .foregroundStyle(Paper.action)
      case .starting, .listening, .finishing:
        Image(systemName: "mic.fill")
          .font(.system(size: 22))
          .foregroundStyle(Paper.dangerInk)
          .symbolEffect(.pulse, isActive: session.phase == .listening)
      default:
        Image(systemName: "mic")
          .font(.system(size: 22))
          .foregroundStyle(session.phase == .idle ? Paper.textSecondary : Paper.textMuted)
      }
    }
    .frame(width: 32, height: 32)
    .contentShape(Rectangle())
  }

  private var progressDescription: String {
    guard case .installing(let language, let fraction) = session.phase else { return "" }
    return "\(DictationText.downloading(language)), \(Int((fraction * 100).rounded())) %"
  }

  private var consentLanguage: DictationLanguage? {
    if case .askingServerConsent(let language) = session.phase { return language }
    return nil
  }

  private var consentShown: Binding<Bool> {
    Binding(
      get: { consentLanguage != nil },
      set: { shown in
        guard !shown else { return }
        DispatchQueue.main.async { session.dismissServerConsent() }
      })
  }

  private var noticeShown: Binding<Bool> {
    Binding(
      get: { session.notice != nil },
      set: { shown in
        if !shown { session.notice = nil }
      })
  }

  private var noticeView: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(noticeMessage)
        .font(.footnote)
        .foregroundStyle(Paper.text)
        .fixedSize(horizontal: false, vertical: true)
      if session.notice == .accessDenied, let url = URL(string: UIApplication.openSettingsURLString) {
        Link(DictationText.openSettings, destination: url)
          .font(.footnote.weight(.semibold))
          .foregroundStyle(Paper.action)
      }
    }
    .padding(12)
    .frame(maxWidth: 280, alignment: .leading)
    .presentationCompactAdaptation(.popover)
  }

  private var noticeMessage: String {
    switch session.notice {
    case .accessDenied: DictationText.accessDenied
    case .unsupported(let language): DictationText.unsupported(language)
    case .serverDeclined(let language): DictationText.serverDeclined(language)
    case .failed: DictationText.failed
    case nil: ""
    }
  }
}

struct DictationSettingsSection: View {
  private let settings = DictationSettings.shared

  var body: some View {
    Section {
      Picker(selection: Binding(get: { settings.language }, set: { settings.select($0) })) {
        ForEach(DictationLanguage.allCases) { language in
          Text(DictationText.name(language)).tag(language)
        }
      } label: {
        Label(DictationText.language, systemImage: "mic").foregroundStyle(Paper.text)
      }
      .listRowBackground(Paper.surface)
      if let consent = settings.serverConsent(for: settings.language) {
        Toggle(
          DictationText.serverToggle(settings.language),
          isOn: Binding(
            get: { consent },
            set: { settings.setServerConsent($0, for: settings.language) })
        )
        .foregroundStyle(Paper.text)
        .listRowBackground(Paper.surface)
      }
    } header: {
      Text(DictationText.sectionTitle)
        .foregroundStyle(Paper.textMuted)
    } footer: {
      Text(DictationText.footer)
        .foregroundStyle(Paper.textMuted)
    }
  }
}
