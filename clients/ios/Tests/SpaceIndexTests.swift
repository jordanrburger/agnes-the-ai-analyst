import AgnesCore
import XCTest

@testable import AgnesPhone

final class SpaceIndexTests: XCTestCase {
  private func json(_ text: String) -> JSONValue {
    try! JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
  }

  func testTheIndexDecodesGroupsAnUnlabelledGroupLockedItemsAndTheNextOffset() {
    let page = SpaceIndexPage.decode(
      json(
        """
        {"artifact_id": "sp1", "title": "Q3 planning", "home_mode": "index", "index_layout": "list",
         "revision": 4, "partial": false, "next_offset": 50,
         "groups": [
           {"label": "Reports", "items": [
             {"id": "a1", "title": "Revenue", "summary": "Monthly revenue",
              "cover_url": "https://hub.example.com/p/s1/cover.webp",
              "thumb": {"widths": [320], "sha": {"320": "abc"}, "placeholder": "data:image/webp;base64,AA"},
              "updated_at": "2026-11-20T10:00:00Z", "url": "https://artifacts.example.com/p/s1"},
             {"id": "a2", "title": "Payroll", "url": null, "summary": "hidden", "locked": true,
              "request_access_url": "https://agnes.example.com/artifacts-access?share=s2"}
           ]},
           {"label": "Empty", "items": []},
           {"label": null, "items": [{"id": "a3", "title": " ", "locked": true}]}
         ]}
        """))
    XCTAssertEqual(page?.title, "Q3 planning")
    XCTAssertEqual(page?.homeMode, "index")
    XCTAssertEqual(page?.nextOffset, 50)
    XCTAssertEqual(page?.groups.map(\.label), ["Reports", nil])
    let reports = page?.groups.first?.items ?? []
    XCTAssertEqual(reports.map(\.id), ["a1", "a2"])
    XCTAssertEqual(reports.first?.summary, "Monthly revenue")
    XCTAssertEqual(reports.first?.coverURL, "/api/artifacts/a1/cover?w=480&v=abc")
    XCTAssertNil(reports.last?.coverURL)
    XCTAssertFalse(reports.first?.locked ?? true)
    XCTAssertNil(reports.first?.requestAccessURL)
    XCTAssertTrue(reports.last?.locked ?? false)
    XCTAssertNil(reports.last?.summary)
    XCTAssertEqual(reports.last?.requestAccessURL, "https://agnes.example.com/artifacts-access?share=s2")
    let unlabelled = page?.groups.last?.items.first
    XCTAssertEqual(unlabelled?.title, PhoneText.untitled)
    XCTAssertNil(unlabelled?.requestAccessURL)
    XCTAssertNil(SpaceIndexPage.decode(json(#"{"title": "x", "next_offset": null}"#)))
    XCTAssertNil(SpaceIndexPage.decode(json(#"{"title": "x", "groups": [], "next_offset": null}"#))?.nextOffset)
  }

  func testANextPageContinuesItsGroupAndNeverRepeatsAnItem() {
    func item(_ id: String) -> SpaceIndexItem {
      SpaceIndexItem(
        id: id, title: id, summary: nil, coverURL: nil, updatedAt: nil, locked: false, requestAccessURL: nil)
    }
    let first = [SpaceIndexGroup(label: "Reports", items: [item("a1"), item("a2")])]
    let next = [
      SpaceIndexGroup(label: "Reports", items: [item("a2"), item("a3")]),
      SpaceIndexGroup(label: "Old", items: [item("a1")]),
      SpaceIndexGroup(label: nil, items: [item("a4")]),
    ]
    let merged = SpaceIndexPage.appending(next, to: first)
    XCTAssertEqual(merged.map(\.label), ["Reports", nil])
    XCTAssertEqual(merged.first?.items.map(\.id), ["a1", "a2", "a3"])
    XCTAssertEqual(merged.last?.items.map(\.id), ["a4"])
  }

  func testAnIndexHomeRoutesToTheSpaceIndexAndAnAuthoredHomeToTheReader() {
    let info = ArtifactInfo(
      id: "sp1", title: "Q3 planning", headVersion: 3, readerURL: "https://artifacts.example.com/p/s1")
    let home = ArtifactLink(ref: .share("s1"), fragment: "top")
    let index = ArtifactLinkResolver.route(for: home, info: info, homeIsIndex: true)
    XCTAssertTrue(index.spaceIndex)
    XCTAssertEqual(index.id, "sp1")
    XCTAssertEqual(index.title, "Q3 planning")
    XCTAssertFalse(ArtifactLinkResolver.route(for: home, info: info, homeIsIndex: false).spaceIndex)
    let page = ArtifactLink(ref: .id("sp1"), pageID: "pg_1")
    let pageRoute = ArtifactLinkResolver.route(for: page, info: info, homeIsIndex: true)
    XCTAssertFalse(pageRoute.spaceIndex)
    XCTAssertEqual(pageRoute.pageID, "pg_1")
    let pinned = ArtifactLink(ref: .id("sp1"), version: 2)
    XCTAssertFalse(ArtifactLinkResolver.route(for: pinned, info: info, homeIsIndex: true).spaceIndex)
  }

  func testACoverIsFetchedFromTheInstanceNeverFromTheReaderHost() {
    let api = AgnesAPI(origin: URL(string: "https://agnes.example.com")!, token: "secret")
    let path = SpaceIndexItem.coverPath("a/1")
    XCTAssertEqual(path, "/api/artifacts/a%2F1/cover?w=480")
    XCTAssertTrue(api.isOnInstance(path))
    XCTAssertFalse(api.isOnInstance("https://hub.example.com/p/s1/cover.webp"))
  }

  func testAReplacedCoverGetsANewImageKey() {
    let before = SpaceIndexItem.coverPath("a1", version: "sha-1")
    let after = SpaceIndexItem.coverPath("a1", version: "sha-2")
    XCTAssertEqual(before, "/api/artifacts/a1/cover?w=480&v=sha%2D1")
    XCTAssertNotEqual(before, after)
    XCTAssertEqual(SpaceIndexItem.coverPath("a1"), "/api/artifacts/a1/cover?w=480")
    let thumb: JSONValue = .object(["sha": .object(["480": .string("abc"), "240": .string("def")])])
    XCTAssertEqual(SpaceIndexItem.coverVersion(thumb), "abc")
    let wide: JSONValue = .object(["sha": .object(["240": .string("s"), "960": .string("w")])])
    XCTAssertEqual(SpaceIndexItem.coverVersion(wide), "w")
    XCTAssertNil(SpaceIndexItem.coverVersion(.object(["widths": .array([])])))
  }
}
