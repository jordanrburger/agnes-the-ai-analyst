import AgnesCore
import Foundation

public enum BundledCLI: Equatable, Sendable {
  case notShipped
  case shipped(launcher: URL, architecture: String, translated: Bool)

  public static var current: BundledCLI {
    current(
      infoDictionary: Bundle.main.infoDictionary,
      resourceURL: Bundle.main.resourceURL,
      translated: ProcessTranslation.isTranslated)
  }

  static func current(
    infoDictionary: [String: Any]?, resourceURL: URL?, translated: Bool = false
  ) -> BundledCLI {
    guard infoDictionary?["AgnesBundledCLI"] as? Bool == true else { return .notShipped }
    let launcher = (resourceURL ?? URL(fileURLWithPath: "/nonexistent"))
      .appendingPathComponent("cli/bin/agnes")
    #if arch(arm64)
      return .shipped(launcher: launcher, architecture: "arm64", translated: translated)
    #else
      return .shipped(launcher: launcher, architecture: "x86_64", translated: translated)
    #endif
  }
}

enum ProcessTranslation {
  static var isTranslated: Bool {
    var value: Int32 = 0
    var size = MemoryLayout<Int32>.size
    guard sysctlbyname("sysctl.proc_translated", &value, &size, nil, 0) == 0 else { return false }
    return value == 1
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

    if case .shipped(let launcher, let architecture, let translated) = bundledCLI {
      return resolveBundled(
        launcher: launcher, architecture: architecture, translated: translated,
        fileManager: fileManager)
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

  private static func resolveBundled(
    launcher: URL,
    architecture: String,
    translated: Bool,
    fileManager: FileManager
  ) -> Result<URL, ExecutableLocationError> {
    let cliDirectory = launcher.deletingLastPathComponent().deletingLastPathComponent()
    func hasInterpreter(_ tree: String) -> Bool {
      fileManager.isExecutableFile(
        atPath: cliDirectory.appendingPathComponent("\(tree)/bin/python3").path)
    }
    guard fileManager.isExecutableFile(atPath: launcher.path) else {
      return .failure(ExecutableLocationError(Vocabulary.desktopCliDamaged))
    }
    if hasInterpreter(architecture) {
      return .success(launcher)
    }
    switch architecture {
    case "arm64" where hasInterpreter("x86_64"):
      return .failure(ExecutableLocationError(Vocabulary.desktopCliForIntel))
    case "x86_64" where hasInterpreter("arm64"):
      return .failure(
        ExecutableLocationError(
          translated ? Vocabulary.desktopCliOpenWithoutRosetta : Vocabulary.desktopCliForAppleSilicon))
    default:
      return .failure(ExecutableLocationError(Vocabulary.desktopCliDamaged))
    }
  }

  private static func unique(_ paths: [String]) -> [String] {
    var seen = Set<String>()
    return paths.filter { seen.insert($0).inserted }
  }
}
