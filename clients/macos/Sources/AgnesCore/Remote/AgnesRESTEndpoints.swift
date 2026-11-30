import Foundation

extension AgnesRESTClient {
  public func artifacts(query: [URLQueryItem]) async throws -> RemoteArtifactList {
    RemoteArtifactList.decode(try await get("/api/artifacts", query: query))
  }

  public func artifactFacets(query: [URLQueryItem]) async throws -> RemoteArtifactFacets {
    RemoteArtifactFacets.decode(try await get("/api/artifacts/facets", query: query))
  }

  public func artifact(id: String) async throws -> RemoteArtifact {
    guard let artifact = RemoteArtifact.decode(try await get(Self.artifactPath(id))) else {
      throw AgnesRESTError.decoding
    }
    return artifact
  }

  public func artifactPages(id: String) async throws -> [RemoteArtifactPage] {
    RemoteArtifactPage.decodeList(try await get(Self.artifactPath(id) + "/pages"))
  }

  public func artifactVersions(id: String) async throws -> RemoteArtifactVersions {
    RemoteArtifactVersions.decode(try await get(Self.artifactPath(id) + "/versions"))
  }

  public func spaceIndex(id: String, offset: Int = 0, limit: Int = 50) async throws -> RemoteSpaceIndex {
    let value = try await get(
      Self.artifactPath(id) + "/space-index",
      query: [
        URLQueryItem(name: "limit", value: String(limit)),
        URLQueryItem(name: "offset", value: String(offset)),
        URLQueryItem(name: "include_locked", value: "true"),
      ])
    guard let index = RemoteSpaceIndex.decode(value) else { throw AgnesRESTError.decoding }
    return index
  }

  public func embedCode(artifactID: String, version: Int, pageID: String?) async throws -> RemoteEmbedCode {
    do {
      return try await mintEmbedCode(artifactID: artifactID, version: version, pageID: pageID, purpose: .view)
    } catch let error as AgnesRESTError where Self.viewPurposeRefused(error) {
      return try await mintEmbedCode(artifactID: artifactID, version: version, pageID: pageID, purpose: .embed)
    }
  }

  public static func viewPurposeRefused(_ error: AgnesRESTError) -> Bool {
    switch error {
    case .server(422, _, _): true
    case .conflict(let code): code == "artifact_viewer_disabled"
    default: false
    }
  }

  public func artifactOpened(id: String) async throws {
    _ = try await post(Self.artifactPath(id) + "/opened")
  }

  public func comments(artifactID: String, pageID: String?, allPages: Bool = false) async throws
    -> RemoteCommentListing
  {
    var query = [URLQueryItem(name: "origin", value: "comment")]
    if allPages {
      query.append(URLQueryItem(name: "all_pages", value: "true"))
    } else if let pageID {
      query.append(URLQueryItem(name: "page_id", value: pageID))
    }
    guard let listing = RemoteCommentListing.decode(try await get(Self.commentsPath(artifactID), query: query))
    else { throw AgnesRESTError.decoding }
    return listing
  }

  public func postComment(
    artifactID: String, version: Int, pageID: String?, body: String, selector: PassageAnchor? = nil
  ) async throws {
    var fields: [String: JSONValue] = ["body": .string(body), "version": .number(Double(version))]
    if let pageID { fields["page_id"] = .string(pageID) }
    if let selector {
      fields["selector"] = .object([
        "exact": .string(selector.exact), "prefix": .string(selector.prefix), "suffix": .string(selector.suffix),
      ])
    }
    _ = try await post(Self.commentsPath(artifactID), body: .object(fields))
  }

  public func postReply(artifactID: String, threadID: String, body: String) async throws {
    _ = try await post(
      Self.commentsPath(artifactID) + "/\(Self.segment(threadID))/replies",
      body: .object(["body": .string(body)]))
  }

  public func artifactsPageData() async throws -> RemoteArtifactsPageData {
    RemoteArtifactsPageData.decode(try await get("/api/page-data/artifacts"))
  }

  public func coverData(path: String) async throws -> Data {
    try await data(for: path, accept: "image/*", maxBytes: 4 * 1024 * 1024)
  }

  public func needsYouCount() async throws -> RemoteNeedsYouCount? {
    RemoteNeedsYouCount.decode(try await get("/api/notifications/unread-count"))
  }

  static func artifactPath(_ id: String) -> String { "/api/artifacts/\(segment(id))" }

  static func commentsPath(_ id: String) -> String { artifactPath(id) + "/comments" }

  private func mintEmbedCode(
    artifactID: String, version: Int, pageID: String?, purpose: RemoteEmbedPurpose
  ) async throws -> RemoteEmbedCode {
    var body: [String: JSONValue] = [
      "versions": .array([.number(Double(version))]), "purpose": .string(purpose.rawValue),
    ]
    if let pageID { body["page_id"] = .string(pageID) }
    let value = try await post(Self.artifactPath(artifactID) + "/embed-codes", body: .object(body))
    guard let code = remoteText(value["codes"]?[String(version)]) else { throw AgnesRESTError.decoding }
    return RemoteEmbedCode(code: code, purpose: purpose)
  }
}
