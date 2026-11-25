import XCTest

@testable import AgnesPhone

final class AgnesAPITests: XCTestCase {
  private final class Recorder: URLProtocol {
    nonisolated(unsafe) static var seen: [URLRequest] = []
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
      Self.seen.append(request)
      let head = HTTPURLResponse(url: request.url!, statusCode: 204, httpVersion: nil, headerFields: nil)!
      client?.urlProtocol(self, didReceive: head, cacheStoragePolicy: .notAllowed)
      client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
  }

  private final class Failing: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
      let code = URLError.Code(rawValue: Int(request.url!.lastPathComponent)!)
      client?.urlProtocol(self, didFailWithError: URLError(code))
    }
    override func stopLoading() {}
  }

  func testARequestCountsAsNeverSentOnlyForAFailureBeforeAnyByte() async {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [Failing.self]
    let session = URLSession(configuration: configuration)
    let codes: [(URLError.Code, Bool)] = [
      (.notConnectedToInternet, true), (.cannotConnectToHost, true), (.networkConnectionLost, false), (.timedOut, false),
    ]
    for (code, unsent) in codes {
      let witness = SendWitness()
      do {
        _ = try await session.data(from: URL(string: "https://agnes.example.com/\(code.rawValue)")!, delegate: witness)
        XCTFail("\(code)")
      } catch {
        XCTAssertEqual(witness.neverLeft(error), unsent, "\(code)")
      }
    }
    XCTAssertFalse(SendWitness().neverLeft(URLError(.notConnectedToInternet)))
  }

  func testAnOpeningIsCountedOncePerArtifactAndPostedWithTheSignIn() async throws {
    var openings = ArtifactOpenings()
    XCTAssertFalse(openings.counts(nil))
    XCTAssertTrue(openings.counts("art_1"))
    XCTAssertFalse(openings.counts(nil))
    XCTAssertFalse(openings.counts("art_1"))
    XCTAssertTrue(openings.counts("art_2"))
    Recorder.seen = []
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [Recorder.self]
    let api = AgnesAPI(
      origin: URL(string: "https://agnes.example.com")!, token: "pat", session: URLSession(configuration: configuration))
    try await api.artifactOpened(id: "art_1")
    XCTAssertEqual(Recorder.seen.map(\.httpMethod), ["POST"])
    XCTAssertEqual(Recorder.seen.first?.url?.path, "/api/artifacts/art_1/opened")
    XCTAssertEqual(Recorder.seen.first?.value(forHTTPHeaderField: "Authorization"), "Bearer pat")
  }

  func testTheSocketURLStaysOnTheChosenOriginAndCarriesOnlyTheTicket() {
    let origin = URL(string: "https://agnes.example.com")!
    XCTAssertEqual(
      AgnesAPI.socketURL("/api/chat/sessions/s1/stream?ticket=abc", origin: origin)?.absoluteString,
      "wss://agnes.example.com/api/chat/sessions/s1/stream?ticket=abc&last_seq=0")
    XCTAssertEqual(
      AgnesAPI.socketURL("wss://agnes.example.com:443/api/chat/sessions/s1/join?ticket=abc", origin: origin)?
        .absoluteString,
      "wss://agnes.example.com/api/chat/sessions/s1/join?ticket=abc&last_seq=0")
    let refused = [
      "wss://user:secret@agnes.example.com/api/chat/sessions/s1/stream?ticket=abc",
      "wss://user@agnes.example.com/api/chat/sessions/s1/stream?ticket=abc",
      "/api/chat/sessions/s1/stream?ticket=abc&token=other",
      "/api/chat/sessions/s1/stream",
      "wss://evil.example.com/api/chat/sessions/s1/stream?ticket=abc",
      "wss://agnes.example.com:8443/api/chat/sessions/s1/stream?ticket=abc",
      "ws://agnes.example.com/api/chat/sessions/s1/stream?ticket=abc",
      "/api/other?ticket=abc",
    ]
    for raw in refused {
      XCTAssertNil(AgnesAPI.socketURL(raw, origin: origin), raw)
    }
  }

  func testARedirectToAnotherHostDropsTheTokenAndARedirectOffHttpsIsRefused() {
    var request = URLRequest(url: URL(string: "https://storage.example.com/cover.png")!)
    request.setValue("Bearer secret", forHTTPHeaderField: "Authorization")
    let origin = URL(string: "https://agnes.example.com/api/artifacts/a1/cover")!
    XCTAssertNil(RedirectGuard.redirected(request, from: origin)?.value(forHTTPHeaderField: "Authorization"))
    var same = URLRequest(url: URL(string: "https://agnes.example.com:443/other")!)
    same.setValue("Bearer secret", forHTTPHeaderField: "Authorization")
    XCTAssertEqual(RedirectGuard.redirected(same, from: origin)?.value(forHTTPHeaderField: "Authorization"), "Bearer secret")
    XCTAssertNil(RedirectGuard.redirected(URLRequest(url: URL(string: "http://agnes.example.com/x")!), from: origin))
  }

  func testOnlyAFeatureOffOrNotASpaceAnswerMeansTheHomeIsNotAnIndex() {
    XCTAssertTrue(AgnesAPI.noSpaceIndex(.server(status: 404, code: "artifact_space_reader_disabled", message: nil)))
    XCTAssertTrue(AgnesAPI.noSpaceIndex(.server(status: 404, code: "artifact_knowledge_spaces_disabled", message: nil)))
    XCTAssertTrue(AgnesAPI.noSpaceIndex(.server(status: 404, code: "not_found", message: "no such Space")))
    XCTAssertFalse(AgnesAPI.noSpaceIndex(.server(status: 404, code: "artifact_not_found", message: nil)))
    XCTAssertFalse(AgnesAPI.noSpaceIndex(.server(status: 404, code: "not_found", message: "no such artifact")))
    XCTAssertFalse(AgnesAPI.noSpaceIndex(.server(status: 403, code: "insufficient_level", message: nil)))
  }
}
