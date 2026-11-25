import SwiftUI

struct SignInView: View {
  @Environment(AppModel.self) private var app
  let notice: String?
  var adding = false
  @FocusState private var fieldFocused: Bool

  var body: some View {
    @Bindable var app = app
    ScrollView {
      VStack(alignment: .leading, spacing: 20) {
        Text(PhoneText.brand)
          .font(.largeTitle.bold())
          .foregroundStyle(Paper.action)
          .accessibilityAddTraits(.isHeader)
          .padding(.top, adding ? 32 : 48)
        VStack(alignment: .leading, spacing: 8) {
          Text(adding ? PhoneText.addServerTitle : PhoneText.signInTitle)
            .font(.title2.weight(.semibold))
            .foregroundStyle(Paper.text)
          Text(adding ? PhoneText.addServerLede : PhoneText.signInLede)
            .font(.body)
            .foregroundStyle(Paper.textSecondary)
        }
        if let notice {
          Text(notice)
            .font(.callout)
            .foregroundStyle(Paper.infoInk)
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 10).fill(Paper.infoBackground))
        }
        VStack(alignment: .leading, spacing: 6) {
          Text(PhoneText.instanceLabel)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Paper.textSecondary)
          TextField(PhoneText.instancePlaceholder, text: $app.typedInstance)
            .keyboardType(.URL)
            .textContentType(.URL)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .submitLabel(.go)
            .focused($fieldFocused)
            .onSubmit(signIn)
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surface))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(Paper.border))
            .accessibilityLabel(PhoneText.instanceLabel)
        }
        if let error = app.signInError {
          Text(error)
            .font(.callout)
            .foregroundStyle(ServerText.isCalm(error) ? Paper.textSecondary : Paper.dangerInk)
        }
        Button(action: signIn) {
          HStack(spacing: 8) {
            if app.signingIn { ProgressView().tint(Paper.actionInk) }
            Text(app.signingIn ? PhoneText.signingIn : PhoneText.signInButton)
              .font(.headline)
          }
          .frame(maxWidth: .infinity)
          .padding(.vertical, 6)
        }
        .buttonStyle(.borderedProminent)
        .tint(Paper.actionFill)
        .foregroundStyle(Paper.actionInk)
        .disabled(app.signingIn || app.typedInstance.trimmingCharacters(in: .whitespaces).isEmpty)
        if adding {
          Button(PhoneText.cancel) { app.addingServer = false }
            .frame(maxWidth: .infinity)
            .foregroundStyle(Paper.textSecondary)
            .disabled(app.signingIn)
        }
      }
      .padding(.horizontal, 24)
      .frame(maxWidth: 520)
      .frame(maxWidth: .infinity)
    }
    .scrollDismissesKeyboard(.interactively)
    .background(Paper.canvas.ignoresSafeArea())
  }

  private func signIn() {
    fieldFocused = false
    Task { await app.signIn() }
  }
}
