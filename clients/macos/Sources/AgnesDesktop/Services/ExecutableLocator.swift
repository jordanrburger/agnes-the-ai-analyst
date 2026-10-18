import Foundation

public enum BundledCLI: Equatable, Sendable {
  case notShipped
  case shipped(launcher: URL, architecture: String)

  public static var current: BundledCLI {
    current(infoDictionary: Bundle.main.infoDictionary, resourceURL: Bundle.main.resourceURL)
  }

  static func current(infoDictionary: [String: Any]?, resourceURL: URL?) -> BundledCLI {
    guard infoDictionary?["AgnesBundledCLI"] as? Bool == true else { return .notShipped }
    let launcher = (resourceURL ?? URL(fileURLWithPath: "/nonexistent"))
      .appendingPathComponent("cli/bin/agnes")
    #if arch(arm64)
      return .shipped(launcher: launcher, architecture: "arm64")
    #else
      return .shipped(launcher: launcher, architecture: "x86_64")
    #endif
  }
}

public enum ExecutableLocator {
  public static func resolve(preferredPath: String?) -> Result<URL, ExecutableLocationError> {
    resolve(
      preferredPath: preferredPath,
      bundledCLI: .current,
      environment: ProcessInfo.processInfo.environment,
      fileManager: .default,
      homeDirectory: FileManager.default.homeDirectoryForCurrentUser,
      guiSearchDirectories: defaultGUISearchDirectories
    )
  }

  static let defaultGUISearchDirectories = [
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
  ]

  static func resolve(
    preferredPath: String?,
    bundledCLI: BundledCLI,
    environment: [String: String],
    fileManager: FileManager,
    homeDirectory: URL,
    guiSearchDirectories: [String]
  ) -> Result<URL, ExecutableLocationError> {
    let trimmedPreferred = (preferredPath ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !trimmedPreferred.isEmpty {
      guard fileManager.isExecutableFile(atPath: trimmedPreferred) else {
        return .failure("The Agnes CLI path in Settings is not an executable file: \(trimmedPreferred)")
      }
      return .success(URL(fileURLWithPath: trimmedPreferred))
    }

    if case .shipped(let launcher, let architecture) = bundledCLI {
      let interpreter = launcher.deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("\(architecture)/bin/python3")
      guard fileManager.isExecutableFile(atPath: launcher.path),
        fileManager.isExecutableFile(atPath: interpreter.path)
      else {
        return .failure(ExecutableLocationError(Vocabulary.desktopCliDamaged))
      }
      return .success(launcher)
    }

    let pathDirectories = (environment["PATH"] ?? "")
      .split(separator: ":", omittingEmptySubsequences: true)
      .map(String.init)
    let userDirectories = [
      homeDirectory.appendingPathComponent("bin").path,
      homeDirectory.appendingPathComponent(".local/bin").path,
    ]
    let directories = unique(pathDirectories + guiSearchDirectories + userDirectories)

    for directory in directories {
      let candidate = URL(fileURLWithPath: directory).appendingPathComponent("agnes")
      if fileManager.isExecutableFile(atPath: candidate.path) {
        return .success(candidate)
      }
    }
    return .failure("Agnes CLI was not found. Choose its executable in Settings.")
  }

  private static func unique(_ paths: [String]) -> [String] {
    var seen = Set<String>()
    return paths.filter { seen.insert($0).inserted }
  }
}
