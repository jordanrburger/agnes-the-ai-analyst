import AgnesCore
import Foundation

enum SocketEvent: Sendable {
  case frame(JSONValue)
  case closed(code: Int, reason: String?, httpStatus: Int?)
}

final class ChatSocket: NSObject, URLSessionWebSocketDelegate, @unchecked Sendable {
  static let ticketRejectedCode = 4401
  static let sessionNotFoundCode = 4404

  let events: AsyncStream<SocketEvent>
  private let continuation: AsyncStream<SocketEvent>.Continuation
  private let lock = NSLock()
  private var finished = false
  private var session: URLSession?
  private var task: URLSessionWebSocketTask?

  init(url: URL) {
    var continuation: AsyncStream<SocketEvent>.Continuation!
    events = AsyncStream { continuation = $0 }
    self.continuation = continuation
    super.init()
    let configuration = URLSessionConfiguration.default
    configuration.waitsForConnectivity = false
    let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    self.session = session
    task = session.webSocketTask(with: url)
  }

  func start() {
    task?.resume()
    receiveNext()
  }

  func send(_ frame: JSONValue) async throws {
    guard let task else { throw URLError(.notConnectedToInternet) }
    let data = try JSONEncoder().encode(frame)
    try await task.send(.string(String(decoding: data, as: UTF8.self)))
  }

  func close() {
    task?.cancel(with: .normalClosure, reason: nil)
    finish(code: URLSessionWebSocketTask.CloseCode.normalClosure.rawValue, reason: nil, httpStatus: nil)
  }

  private func receiveNext() {
    task?.receive { [weak self] result in
      guard let self else { return }
      switch result {
      case .success(let message):
        let data: Data
        switch message {
        case .string(let text): data = Data(text.utf8)
        case .data(let raw): data = raw
        @unknown default: data = Data()
        }
        if let value = try? JSONDecoder().decode(JSONValue.self, from: data) {
          self.continuation.yield(.frame(value))
        }
        self.receiveNext()
      case .failure:
        break
      }
    }
  }

  private func finish(code: Int, reason: String?, httpStatus: Int?) {
    lock.lock()
    let alreadyFinished = finished
    finished = true
    lock.unlock()
    guard !alreadyFinished else { return }
    continuation.yield(.closed(code: code, reason: reason, httpStatus: httpStatus))
    continuation.finish()
    session?.invalidateAndCancel()
  }

  func urlSession(
    _ session: URLSession, webSocketTask: URLSessionWebSocketTask,
    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?
  ) {
    finish(
      code: closeCode.rawValue, reason: reason.map { String(decoding: $0, as: UTF8.self) },
      httpStatus: nil)
  }

  func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
    let status = (task.response as? HTTPURLResponse)?.statusCode
    let code = (task as? URLSessionWebSocketTask)?.closeCode.rawValue ?? 0
    finish(code: code, reason: error?.localizedDescription, httpStatus: status)
  }
}
