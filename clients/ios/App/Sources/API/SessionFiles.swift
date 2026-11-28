import CryptoKit
import Foundation

final class SameOriginRedirects: NSObject, URLSessionTaskDelegate, Sendable {
  static let shared = SameOriginRedirects()

  static func redirected(_ request: URLRequest, from source: URL?) -> URLRequest? {
    guard let target = request.url, target.scheme?.lowercased() == "https", let source,
      RedirectGuard.sameOrigin(source, target)
    else { return nil }
    return request
  }

  func urlSession(
    _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest
  ) async -> URLRequest? {
    Self.redirected(request, from: response.url ?? task.currentRequest?.url)
  }
}

extension AgnesAPI {
  static let maxSessionFileBytes = 100 * 1024 * 1024
  static let maxChatImageBytes = 20 * 1024 * 1024
  static let writeChunkBytes = 64 * 1024

  var credentialIdentity: String {
    let digest = SHA256.hash(data: Data((token ?? "").utf8)).map { String(format: "%02x", $0) }.joined()
    return origin.absoluteString + "|" + digest
  }

  func chatImageData(_ raw: String) async throws -> Data {
    guard let url = resolve(raw), RedirectGuard.sameOrigin(url, origin) else { throw APIError.invalidResponse }
    var request = URLRequest(url: url)
    request.setValue(AgnesAPI.clientName, forHTTPHeaderField: AgnesAPI.clientHeader)
    request.timeoutInterval = timeout
    request.setValue("image/*", forHTTPHeaderField: "Accept")
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    let (bytes, response): (URLSession.AsyncBytes, URLResponse)
    do {
      (bytes, response) = try await session.bytes(for: request, delegate: SameOriginRedirects.shared)
    } catch {
      throw APIError.transport(error.localizedDescription)
    }
    guard let http = response as? HTTPURLResponse, let final = http.url, RedirectGuard.sameOrigin(final, origin)
    else { throw APIError.invalidResponse }
    guard (200..<300).contains(http.statusCode) else {
      throw APIError.normalize(status: http.statusCode, body: Data(), retryAfter: nil)
    }
    guard http.expectedContentLength <= Int64(Self.maxChatImageBytes) else { throw APIError.invalidResponse }
    var data = Data()
    if http.expectedContentLength > 0 { data.reserveCapacity(Int(http.expectedContentLength)) }
    do {
      for try await byte in bytes {
        guard data.count < Self.maxChatImageBytes else { throw APIError.invalidResponse }
        data.append(byte)
      }
    } catch let error as APIError {
      throw error
    } catch {
      throw APIError.transport(error.localizedDescription)
    }
    try Task.checkCancellation()
    return data
  }

  func downloadSessionFile(sessionID: String, path: String, name: String) async throws -> URL {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else {
      throw APIError.invalidResponse
    }
    components.percentEncodedPath = "/api/chat/sessions/\(Self.segment(sessionID))/files/download"
    components.queryItems = [URLQueryItem(name: "path", value: path)]
    components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
    guard let url = components.url, RedirectGuard.sameOrigin(url, origin) else { throw APIError.invalidResponse }
    var request = URLRequest(url: url)
    request.setValue(AgnesAPI.clientName, forHTTPHeaderField: AgnesAPI.clientHeader)
    request.timeoutInterval = max(timeout, 120)
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    let session = session
    let origin = origin
    return try await Task.detached(priority: .userInitiated) {
      let (bytes, response): (URLSession.AsyncBytes, URLResponse)
      do {
        (bytes, response) = try await session.bytes(for: request, delegate: SameOriginRedirects.shared)
      } catch {
        throw APIError.transport(error.localizedDescription)
      }
      guard let http = response as? HTTPURLResponse, let final = http.url, RedirectGuard.sameOrigin(final, origin)
      else { throw APIError.invalidResponse }
      guard (200..<300).contains(http.statusCode) else {
        throw APIError.normalize(status: http.statusCode, body: Data(), retryAfter: nil)
      }
      guard http.expectedContentLength <= Int64(Self.maxSessionFileBytes) else { throw APIError.invalidResponse }
      let target = try Self.shareURL(named: name)
      guard
        FileManager.default.createFile(
          atPath: target.path, contents: nil, attributes: [.protectionKey: FileProtectionType.complete])
      else { throw APIError.invalidResponse }
      do {
        let handle = try FileHandle(forWritingTo: target)
        defer { try? handle.close() }
        var buffer = Data()
        buffer.reserveCapacity(Self.writeChunkBytes)
        var total = 0
        for try await byte in bytes {
          total += 1
          guard total <= Self.maxSessionFileBytes else { throw APIError.invalidResponse }
          buffer.append(byte)
          if buffer.count >= Self.writeChunkBytes {
            try handle.write(contentsOf: buffer)
            buffer.removeAll(keepingCapacity: true)
          }
        }
        if !buffer.isEmpty { try handle.write(contentsOf: buffer) }
      } catch {
        try? FileManager.default.removeItem(at: target.deletingLastPathComponent())
        throw error as? APIError ?? APIError.transport(error.localizedDescription)
      }
      return target
    }.value
  }

  static var shareRoot: URL {
    FileManager.default.temporaryDirectory.appendingPathComponent("agnes-files", isDirectory: true)
  }

  static func removeShareFolder(of file: URL) {
    let folder = file.deletingLastPathComponent()
    guard folder.deletingLastPathComponent().standardizedFileURL == shareRoot.standardizedFileURL else { return }
    try? FileManager.default.removeItem(at: folder)
  }

  static func removeStaleShareFiles() {
    try? FileManager.default.removeItem(at: shareRoot)
  }

  static func shareURL(named name: String) throws -> URL {
    let base = (name as NSString).lastPathComponent
      .replacingOccurrences(of: ":", with: "-")
      .trimmingCharacters(in: CharacterSet(charactersIn: ". ").union(.whitespacesAndNewlines))
    let folder = shareRoot.appendingPathComponent(UUID().uuidString, isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    return folder.appendingPathComponent(base.isEmpty ? "file" : base)
  }
}
