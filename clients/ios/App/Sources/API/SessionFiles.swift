import Foundation

extension AgnesAPI {
  static let maxSessionFileBytes = 100 * 1024 * 1024

  func sessionFileData(sessionID: String, path: String) async throws -> Data {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else {
      throw APIError.invalidResponse
    }
    components.percentEncodedPath = "/api/chat/sessions/\(Self.segment(sessionID))/files/download"
    components.queryItems = [URLQueryItem(name: "path", value: path)]
    components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
    guard let url = components.url, RedirectGuard.sameOrigin(url, origin) else { throw APIError.invalidResponse }
    var request = URLRequest(url: url)
    request.timeoutInterval = max(timeout, 120)
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    let (data, response): (Data, URLResponse)
    do {
      (data, response) = try await session.data(for: request, delegate: RedirectGuard.shared)
    } catch {
      throw APIError.transport(error.localizedDescription)
    }
    guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
    guard (200..<300).contains(http.statusCode) else {
      throw APIError.normalize(status: http.statusCode, body: data, retryAfter: nil)
    }
    guard data.count <= Self.maxSessionFileBytes else { throw APIError.invalidResponse }
    return data
  }

  static func shareableFile(named name: String, data: Data) throws -> URL {
    let base = (name as NSString).lastPathComponent
      .replacingOccurrences(of: ":", with: "-")
      .trimmingCharacters(in: CharacterSet(charactersIn: ". ").union(.whitespacesAndNewlines))
    let folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("agnes-files", isDirectory: true)
      .appendingPathComponent(UUID().uuidString, isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let url = folder.appendingPathComponent(base.isEmpty ? "file" : base)
    try data.write(to: url, options: [.atomic, .completeFileProtection])
    return url
  }
}
