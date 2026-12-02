import AgnesCore
import Foundation

enum SocketEvent: Sendable {
  case frame(JSONValue)
  case closed(code: Int, reason: String?, httpStatus: Int?)
}

protocol WebSocketTransport: AnyObject, Sendable {
  var closeCode: Int { get }
  var closeReason: String? { get }
  var httpStatus: Int? { get }
  func setCloseHandler(_ handler: @escaping @Sendable (Int, String?, Int?) -> Void)
  func resume()
  func receive() async throws -> URLSessionWebSocketTask.Message
  func send(_ message: URLSessionWebSocketTask.Message) async throws
  func cancel()
}

final class ChatSocket: @unchecked Sendable {
  static let ticketRejectedCode = 4401
  static let sessionNotFoundCode = 4404
  static let sessionRefusedCode = 4409
  static let abnormalClosureCode = 1006
  static let closeGraceNanoseconds: UInt64 = 300_000_000

  let events: AsyncStream<SocketEvent>
  private let continuation: AsyncStream<SocketEvent>.Continuation
  private let transport: WebSocketTransport
  private let lock = NSLock()
  private var finished = false

  convenience init(url: URL) {
    self.init(transport: URLSessionSocketTransport(url: url))
  }

  init(transport: WebSocketTransport) {
    var continuation: AsyncStream<SocketEvent>.Continuation!
    events = AsyncStream { continuation = $0 }
    self.continuation = continuation
    self.transport = transport
    transport.setCloseHandler { [weak self] code, reason, status in
      self?.finish(code: code, reason: reason, httpStatus: status)
    }
  }

  func start() {
    transport.resume()
    Task { await receiveLoop() }
  }

  func send(_ frame: JSONValue) async throws {
    let data = try JSONEncoder().encode(frame)
    try await transport.send(.string(String(decoding: data, as: UTF8.self)))
  }

  func close() {
    finish(code: URLSessionWebSocketTask.CloseCode.normalClosure.rawValue, reason: nil, httpStatus: nil)
  }

  private func receiveLoop() async {
    while true {
      let message: URLSessionWebSocketTask.Message
      do {
        message = try await transport.receive()
      } catch {
        if transport.closeCode <= 0 || transport.closeReason == nil {
          try? await Task.sleep(nanoseconds: Self.closeGraceNanoseconds)
        }
        let code = transport.closeCode
        finish(
          code: code > 0 ? code : Self.abnormalClosureCode,
          reason: transport.closeReason ?? error.localizedDescription, httpStatus: transport.httpStatus)
        return
      }
      let data: Data
      switch message {
      case .string(let text): data = Data(text.utf8)
      case .data(let raw): data = raw
      @unknown default: data = Data()
      }
      if let value = try? JSONDecoder().decode(JSONValue.self, from: data) {
        continuation.yield(.frame(value))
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
    transport.cancel()
  }
}

final class URLSessionSocketTransport: NSObject, WebSocketTransport, URLSessionWebSocketDelegate,
  @unchecked Sendable
{
  private let lock = NSLock()
  private var session: URLSession?
  private var task: URLSessionWebSocketTask?
  private var closeHandler: (@Sendable (Int, String?, Int?) -> Void)?

  init(url: URL) {
    super.init()
    let configuration = URLSessionConfiguration.default
    configuration.waitsForConnectivity = false
    let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    self.session = session
    task = session.webSocketTask(with: url)
  }

  var closeCode: Int { task?.closeCode.rawValue ?? 0 }

  var closeReason: String? { Self.text(task?.closeReason) }

  static func text(_ data: Data?) -> String? {
    guard let data, !data.isEmpty else { return nil }
    return String(decoding: data, as: UTF8.self)
  }

  var httpStatus: Int? { (task?.response as? HTTPURLResponse)?.statusCode }

  func setCloseHandler(_ handler: @escaping @Sendable (Int, String?, Int?) -> Void) {
    lock.lock()
    closeHandler = handler
    lock.unlock()
  }

  func resume() { task?.resume() }

  func receive() async throws -> URLSessionWebSocketTask.Message {
    guard let task else { throw URLError(.cancelled) }
    return try await task.receive()
  }

  func send(_ message: URLSessionWebSocketTask.Message) async throws {
    guard let task else { throw URLError(.notConnectedToInternet) }
    try await task.send(message)
  }

  func cancel() {
    task?.cancel(with: .normalClosure, reason: nil)
    session?.invalidateAndCancel()
  }

  private func notifyClose(code: Int, reason: String?, status: Int?) {
    lock.lock()
    let handler = closeHandler
    closeHandler = nil
    lock.unlock()
    handler?(code, reason, status)
  }

  func urlSession(
    _ session: URLSession, webSocketTask: URLSessionWebSocketTask,
    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?
  ) {
    notifyClose(code: closeCode.rawValue, reason: Self.text(reason), status: nil)
  }

  func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
    let status = (task.response as? HTTPURLResponse)?.statusCode
    let socketTask = task as? URLSessionWebSocketTask
    let code = socketTask?.closeCode.rawValue ?? 0
    notifyClose(
      code: code > 0 ? code : ChatSocket.abnormalClosureCode,
      reason: Self.text(socketTask?.closeReason) ?? error?.localizedDescription, status: status)
  }
}
