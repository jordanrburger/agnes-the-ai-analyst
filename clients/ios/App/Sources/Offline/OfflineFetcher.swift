import Foundation

struct OfflineRequest: Sendable {
  let url: URL
  let limit: Int
  let types: Set<String>
  var allowsExpensive = true
  var allowsConstrained = true
  var meter: OfflineMeter?
}

struct OfflineResponse: Sendable {
  let status: Int
  let type: String
  let policy: String
  let data: Data
}

enum OfflineFetchError: Error, Equatable {
  case tooLarge
  case type(String)
}

protocol OfflineFetching: Sendable {
  func fetch(_ request: OfflineRequest) async throws -> OfflineResponse
  func finish()
}

final class ReaderFetcher: NSObject, OfflineFetching, URLSessionDataDelegate, @unchecked Sendable {
  private struct Job {
    let request: OfflineRequest
    let continuation: CheckedContinuation<OfflineResponse, Error>
    var head: HTTPURLResponse?
    var data = Data()
    var failure: Error?
  }

  private let lock = NSLock()
  private var jobs: [Int: Job] = [:]
  private var session: URLSession!

  init(protocols: [AnyClass]? = nil) {
    super.init()
    session = URLSession(configuration: Self.configuration(protocols: protocols), delegate: self, delegateQueue: nil)
  }

  static func configuration(protocols: [AnyClass]?) -> URLSessionConfiguration {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.httpCookieStorage = nil
    configuration.httpShouldSetCookies = false
    configuration.httpCookieAcceptPolicy = .never
    configuration.urlCache = nil
    configuration.urlCredentialStorage = nil
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    configuration.waitsForConnectivity = false
    configuration.timeoutIntervalForRequest = 30
    configuration.timeoutIntervalForResource = 120
    if let protocols { configuration.protocolClasses = protocols }
    return configuration
  }

  func fetch(_ request: OfflineRequest) async throws -> OfflineResponse {
    try Task.checkCancellation()
    var asked = URLRequest(url: request.url)
    asked.allowsExpensiveNetworkAccess = request.allowsExpensive
    asked.allowsConstrainedNetworkAccess = request.allowsConstrained
    let task = session.dataTask(with: asked)
    return try await withTaskCancellationHandler {
      try await withCheckedThrowingContinuation { continuation in
        lock.withLock { jobs[task.taskIdentifier] = Job(request: request, continuation: continuation) }
        task.resume()
      }
    } onCancel: {
      task.cancel()
    }
  }

  func finish() { session.finishTasksAndInvalidate() }

  func urlSession(
    _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void
  ) {
    completionHandler(nil)
  }

  func urlSession(
    _ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
  ) {
    let trust = challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust
    completionHandler(trust ? .performDefaultHandling : .rejectProtectionSpace, nil)
  }

  func urlSession(
    _ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void
  ) {
    let allowed = lock.withLock { () -> Bool in
      guard var job = jobs[dataTask.taskIdentifier] else { return false }
      defer { jobs[dataTask.taskIdentifier] = job }
      guard let http = response as? HTTPURLResponse else {
        job.failure = URLError(.badServerResponse)
        return false
      }
      job.head = http
      guard http.statusCode == 200 else { return false }
      let type = Self.type(of: http)
      if !job.request.types.contains(type) {
        job.failure = OfflineFetchError.type(type)
      } else if http.expectedContentLength > Int64(job.request.limit) {
        job.failure = OfflineFetchError.tooLarge
      } else if let meter = job.request.meter, http.expectedContentLength > Int64(meter.remaining) {
        job.failure = OfflineRefusal.tooLarge
      }
      return job.failure == nil
    }
    completionHandler(allowed ? .allow : .cancel)
  }

  func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
    let over = lock.withLock { () -> Bool in
      guard var job = jobs[dataTask.taskIdentifier] else { return true }
      let spent = job.request.meter?.take(data.count) == false
      if job.data.count + data.count > job.request.limit {
        job.failure = OfflineFetchError.tooLarge
        job.data = Data()
      } else if spent {
        job.failure = OfflineRefusal.tooLarge
        job.data = Data()
      } else {
        job.data.append(data)
      }
      jobs[dataTask.taskIdentifier] = job
      return job.failure != nil
    }
    if over { dataTask.cancel() }
  }

  func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
    guard let job = lock.withLock({ jobs.removeValue(forKey: task.taskIdentifier) }) else { return }
    if let failure = job.failure {
      job.continuation.resume(throwing: failure)
    } else if let head = job.head, head.statusCode != 200 || error == nil {
      job.continuation.resume(
        returning: OfflineResponse(
          status: head.statusCode, type: Self.type(of: head),
          policy: head.value(forHTTPHeaderField: "Content-Security-Policy") ?? "", data: job.data))
    } else {
      job.continuation.resume(throwing: error ?? URLError(.badServerResponse))
    }
  }

  private static func type(of response: HTTPURLResponse) -> String {
    (response.value(forHTTPHeaderField: "Content-Type") ?? "").split(separator: ";").first
      .map { $0.trimmingCharacters(in: .whitespaces).lowercased() } ?? ""
  }
}

final class OfflineMeter: @unchecked Sendable {
  private let lock = NSLock()
  private var left: Int

  init(_ limit: Int) { left = limit }

  var remaining: Int { lock.withLock { max(0, left) } }

  func take(_ count: Int) -> Bool {
    lock.withLock {
      left -= count
      return left >= 0
    }
  }
}

final class OfflineBudget: OfflineFetching {
  private let fetcher: any OfflineFetching
  private let expensive: Bool
  private let constrained: Bool
  private let reports: Bool
  private let sharesBudget: Bool
  private let meter: OfflineMeter

  init(_ fetcher: any OfflineFetching, limit: Int, expensive: Bool, constrained: Bool = false, reports: Bool = false, sharesBudget: Bool = false) {
    self.fetcher = fetcher
    self.expensive = expensive
    self.constrained = constrained
    self.reports = reports
    self.sharesBudget = sharesBudget
    meter = OfflineMeter(limit)
  }

  func fetch(_ request: OfflineRequest) async throws -> OfflineResponse {
    guard meter.remaining > 0 else { throw sharesBudget ? OfflineRefusal.budget : .tooLarge }
    do {
      return try await fetcher.fetch(
        OfflineRequest(
          url: request.url, limit: request.limit, types: request.types, allowsExpensive: expensive,
          allowsConstrained: constrained, meter: meter))
    } catch let error as URLError where reports && error.networkUnavailableReason != nil {
      throw OfflineRefusal.metered
    } catch OfflineRefusal.tooLarge where sharesBudget {
      throw OfflineRefusal.budget
    }
  }

  func finish() { fetcher.finish() }
}
