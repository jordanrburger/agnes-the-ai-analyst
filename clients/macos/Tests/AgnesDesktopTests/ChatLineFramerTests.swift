import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatLineFramerTests: XCTestCase {
  private func text(_ lines: [Data]) -> [String] {
    lines.map { String(decoding: $0, as: UTF8.self) }
  }

  func testDelimiterSplitAcrossChunksStillYieldsOneLine() {
    var framer = ChatLineFramer()
    XCTAssertEqual(text(framer.append(Data("{\"a\":1}".utf8))), [])
    XCTAssertEqual(text(framer.append(Data("\n{\"b\"".utf8))), ["{\"a\":1}"])
    XCTAssertEqual(text(framer.append(Data(":2}\n".utf8))), ["{\"b\":2}"])
    XCTAssertEqual(framer.pendingByteCount, 0)
  }

  func testMultiByteUnicodeSplitAcrossChunksSurvivesBecauseWeSplitBytesNotCharacters() {
    var framer = ChatLineFramer()
    // "č" is 0xC4 0x8D. Cutting between the two bytes must not corrupt it.
    let full = Data("{\"t\":\"č\"}\n".utf8)
    let cut = full.firstIndex(of: 0xC4)! + 1
    XCTAssertEqual(text(framer.append(full.subdata(in: 0..<cut))), [])
    XCTAssertEqual(text(framer.append(full.subdata(in: cut..<full.count))), ["{\"t\":\"č\"}"])
  }

  func testManyRecordsInOneChunkAreDeliveredInOrder() {
    var framer = ChatLineFramer()
    let chunk = Data((1...500).map { "{\"n\":\($0)}\n" }.joined().utf8)
    let lines = text(framer.append(chunk))
    XCTAssertEqual(lines.count, 500)
    XCTAssertEqual(lines.first, "{\"n\":1}")
    XCTAssertEqual(lines.last, "{\"n\":500}")
  }

  func testSixtyMegabyteLineIsFramedWithoutQuadraticRescanning() {
    var framer = ChatLineFramer()
    let payload = String(repeating: "x", count: 60 * 1_024 * 1_024)
    let line = Data("{\"c\":\"\(payload)\"}\n".utf8)
    var delivered: [Data] = []
    var offset = 0
    while offset < line.count {
      let end = min(offset + 64 * 1_024, line.count)
      delivered.append(contentsOf: framer.append(line.subdata(in: offset..<end)))
      offset = end
    }
    XCTAssertEqual(delivered.count, 1)
    XCTAssertEqual(delivered[0].count, line.count - 1)
  }

  func testUnterminatedFinalFragmentIsReportedAndDiscardedNeverDelivered() {
    var framer = ChatLineFramer()
    XCTAssertEqual(text(framer.append(Data("{\"ok\":1}\n{\"part".utf8))), ["{\"ok\":1}"])
    XCTAssertEqual(framer.pendingByteCount, 6)
    XCTAssertEqual(framer.discardPartial(), 6)
    XCTAssertEqual(framer.pendingByteCount, 0)
  }

  func testEmptyLinesAreDeliveredAsEmptyDataSoTheCallerCanSkipThem() {
    var framer = ChatLineFramer()
    XCTAssertEqual(text(framer.append(Data("\n{\"a\":1}\n".utf8))), ["", "{\"a\":1}"])
  }

  // MARK: frame cap

  func testTheDefaultFrameCapIsTheSharedStdoutLimit() {
    XCTAssertEqual(ChatLineFramer().maxLineBytes, ChatStdoutLimits.standard.maxFrameBytes)
  }

  func testALineExactlyAtTheCapIsDelivered() {
    var framer = ChatLineFramer(maxLineBytes: 8)
    XCTAssertEqual(text(framer.append(Data("12345678\n".utf8))), ["12345678"])
    XCTAssertNil(framer.overflow)
  }

  func testATerminatedLineOverTheCapIsRefusedButEarlierLinesInTheChunkSurvive() {
    var framer = ChatLineFramer(maxLineBytes: 8)
    let lines = text(framer.append(Data("ok\n0123456789\nlater\n".utf8)))
    XCTAssertEqual(lines, ["ok"], "nothing after the oversized frame may be delivered")
    XCTAssertEqual(framer.overflow, ChatLineFramer.FrameTooLarge(bytes: 10, limit: 8))
    // Once tripped the framer stays tripped and never buffers again.
    XCTAssertEqual(text(framer.append(Data("x\n".utf8))), [])
    XCTAssertEqual(framer.pendingByteCount, 0)
  }

  func testAnUnterminatedLineIsRefusedAsSoonAsItOutgrowsTheCap() {
    var framer = ChatLineFramer(maxLineBytes: 8)
    XCTAssertEqual(text(framer.append(Data("12345".utf8))), [])
    XCTAssertNil(framer.overflow)
    XCTAssertEqual(text(framer.append(Data("6789".utf8))), [])
    XCTAssertEqual(framer.overflow, ChatLineFramer.FrameTooLarge(bytes: 9, limit: 8))
    XCTAssertEqual(framer.pendingByteCount, 0, "the oversized fragment must not stay buffered")
  }
}
