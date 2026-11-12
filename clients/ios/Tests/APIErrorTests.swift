import XCTest

@testable import AgnesPhone

final class APIErrorTests: XCTestCase {
  func testNormalizesTheServerErrorShapes() {
    let cases: [(Int, String, String?, APIError)] = [
      (403, #"{"detail":{"kind":"agent_profiles_disabled"}}"#, nil, .agentsDisabled),
      (409, #"{"detail":{"code":"agent_conversations_disabled"}}"#, nil, .conversationsDisabled),
      (409, #"{"detail":{"code":"agent_topics_disabled"}}"#, nil, .topicsDisabled),
      (409, #"{"detail":{"code":"topic_limit_reached","limit":5}}"#, nil, .topicLimitReached(limit: 5)),
      (501, #"{"error":"requires_postgres_backend","message":"x"}"#, nil, .requiresPostgres),
      (403, #"{"detail":{"code":"chat_access_denied"}}"#, nil, .chatAccessDenied),
      (503, #"{"detail":{"code":"chat_disabled"}}"#, nil, .chatDisabled),
      (503, #"{"error":"push_not_enabled"}"#, nil, .pushNotEnabled),
      (429, #"{"detail":"slow down"}"#, "12", .rateLimited(retryAfterSeconds: 12)),
      (429, "", nil, .rateLimited(retryAfterSeconds: nil)),
      (401, #"{"detail":"Not authenticated"}"#, nil, .unauthorized),
      (404, #"{"detail":"Token not found"}"#, nil, .server(status: 404, code: "Token not found", message: "Token not found")),
      (403, #"{"detail":{"code":"agent_pat_not_allowed","message":"no"}}"#, nil, .server(status: 403, code: "agent_pat_not_allowed", message: "no")),
    ]
    for (status, body, retryAfter, expected) in cases {
      XCTAssertEqual(
        APIError.normalize(status: status, body: Data(body.utf8), retryAfter: retryAfter), expected,
        "\(status) \(body)")
    }
  }
}
