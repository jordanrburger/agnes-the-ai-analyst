import Foundation

@MainActor
public final class AgentInstructionsModel: ObservableObject {
  @Published public private(set) var list: StandingInstructionList?
  @Published public private(set) var availability: CLIFeatureAvailability = .unknown
  @Published public private(set) var isLoading = false
  @Published public private(set) var isMutating = false
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var lastChange: StandingInstructionChange?

  public let agentSlug: String
  private let cli: any AgnesCLIProviding
  private let probe: CLIFeatureProbe

  public init(agentSlug: String, cli: any AgnesCLIProviding = AgnesCLIClient(), probe: CLIFeatureProbe = .shared) {
    self.agentSlug = agentSlug
    self.cli = cli
    self.probe = probe
  }

  public func load(executable: URL) async {
    availability = await probe.availability(.standingInstructions, executable: executable, cli: cli)
    guard availability == .available else { return }
    isLoading = true
    defer { isLoading = false }
    do {
      list = try await cli.standingInstructions(executable: executable, agentSlug: agentSlug)
      errorMessage = nil
    } catch is CancellationError {
      return
    } catch {
      apply(error)
    }
  }

  public func add(_ text: String, executable: URL) async -> Bool {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return false }
    return await mutate(executable: executable) {
      try await self.cli.addStandingInstruction(
        executable: executable, agentSlug: self.agentSlug, text: trimmed)
    }
  }

  public func edit(_ instruction: StandingInstruction, text: String, executable: URL) async -> Bool {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty, trimmed != instruction.text else { return false }
    return await mutate(executable: executable) {
      try await self.cli.editStandingInstruction(
        executable: executable, agentSlug: self.agentSlug, instructionID: instruction.id,
        text: trimmed)
    }
  }

  public func remove(_ instruction: StandingInstruction, executable: URL) async -> Bool {
    await mutate(executable: executable) {
      try await self.cli.removeStandingInstruction(
        executable: executable, agentSlug: self.agentSlug, instructionID: instruction.id)
    }
  }

  public func undoLastChange(executable: URL) async {
    guard let change = lastChange, !isMutating else { return }
    isMutating = true
    defer { isMutating = false }
    do {
      try await cli.undoStandingInstruction(
        executable: executable, agentSlug: agentSlug, revisionID: change.revisionID)
      lastChange = nil
      errorMessage = nil
      await load(executable: executable)
    } catch {
      lastChange = nil
      apply(error)
    }
  }

  private func mutate(
    executable: URL, _ body: @escaping () async throws -> StandingInstructionChange
  ) async -> Bool {
    guard !isMutating, availability == .available else { return false }
    isMutating = true
    defer { isMutating = false }
    do {
      lastChange = try await body()
      errorMessage = nil
      await load(executable: executable)
      return true
    } catch is CancellationError {
      return false
    } catch {
      apply(error)
      return false
    }
  }

  private func apply(_ error: Error) {
    if (error as? AgnesCLIError)?.isCommandUnavailable == true {
      availability = .needsUpdate
      return
    }
    errorMessage = error.localizedDescription
  }
}
