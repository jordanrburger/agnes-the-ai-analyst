import XCTest

@testable import AgnesCore

final class RawSvgFenceTests: XCTestCase {
  static let matplotlib = [
    "<?xml version=\"1.0\" encoding=\"utf-8\" standalone=\"no\"?>",
    "<!DOCTYPE svg PUBLIC \"-//W3C//DTD SVG 1.1//EN\" \"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd\">",
    "<!-- Created with matplotlib (https://matplotlib.org/) -->",
    "<svg xmlns:xlink=\"http://www.w3.org/1999/xlink\" width=\"460.8pt\" height=\"345.6pt\" viewBox=\"0 0 460.8 345.6\" xmlns=\"http://www.w3.org/2000/svg\" version=\"1.1\">",
    " <g id=\"figure_1\">",
    "  <rect id=\"bar_0\" x=\"10\" y=\"20\" width=\"40\" height=\"300\" style=\"fill: #1f77b4\"/>",
    "  <text x=\"10\" y=\"340\">Jul</text>",
    " </g>",
    "</svg>",
  ].joined(separator: "\n")

  func testDrawsAMatplotlibDocumentWithAPrologAsAPicture() {
    let blocks = AgentMarkdownParser.parse(
      SvgFence.fenceRawSvg("Revenue by month:\n\n\(Self.matplotlib)\n\nJuly led."), rich: true)
    XCTAssertEqual(blocks.count, 3)
    XCTAssertEqual(blocks.first, .paragraph("Revenue by month:"))
    XCTAssertEqual(blocks.last, .paragraph("July led."))
    guard case .svg(let document) = blocks[1] else { return XCTFail("expected an svg block, got \(blocks[1])") }
    XCTAssertTrue(document.hasPrefix("<svg "))
    XCTAssertTrue(document.hasSuffix("</svg>"))
  }

  func testLeavesADocumentStillStreamingInAsItWas() {
    let partial = String(Self.matplotlib[..<Self.matplotlib.range(of: "</g>")!.lowerBound])
    XCTAssertEqual(SvgFence.fenceRawSvg(partial), partial)
  }

  func testLeavesADocumentSharingItsBlockWithProseAsItWas() {
    let text = "Here it is:\n\(Self.matplotlib)\nas promised."
    XCTAssertEqual(SvgFence.fenceRawSvg(text), text)
  }
}

final class SvgSanitizerTests: XCTestCase {
  private func elements(_ inner: String, mode: SvgSanitizer.Mode = .fence) throws -> [SvgElement] {
    let svg =
      "<svg xmlns=\"http://www.w3.org/2000/svg\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" viewBox=\"0 0 200 100\">\(inner)</svg>"
    let markup = try XCTUnwrap(SvgSanitizer.sanitize(svg, mode: mode)?.markup)
    return try XCTUnwrap(SvgTree.parse(markup)).allElements()
  }

  private func names(_ elements: [SvgElement]) -> Set<String> { Set(elements.map(\.localName)) }

  func testDropsScriptsForeignObjectsStylesAnimationAndNonSvgElements() throws {
    let kept = try elements(
      "<script>window.pwned = 1</script><foreignObject><div>x</div></foreignObject><style>*{}</style>"
        + "<iframe src=\"https://evil.example\"></iframe>"
        + "<rect width=\"1\" height=\"1\"><animate attributeName=\"x\" to=\"9\"/><set attributeName=\"y\" to=\"1\"/></rect>")
    XCTAssertTrue(
      names(kept).isDisjoint(with: ["script", "foreignobject", "style", "iframe", "div", "animate", "set"]))
    XCTAssertTrue(names(kept).contains("rect"))
  }

  func testDropsEveryEventHandler() throws {
    let kept = try elements("<g onload=\"x()\" onClick=\"y()\"><circle r=\"2\" onmouseover=\"z()\"/></g>")
    let attributes = kept.flatMap { $0.attributes.map { $0.0.lowercased() } }
    XCTAssertFalse(attributes.contains { $0.hasPrefix("on") })
  }

  func testKeepsOnlyInDocumentReferences() throws {
    let kept = try elements(
      "<defs><rect id=\"dot\" width=\"1\" height=\"1\"/></defs><use href=\"#dot\"/>"
        + "<a href=\"https://evil.example\"><text>x</text></a><image xlink:href=\"https://evil.example/i.png\"/>"
        + "<use href=\"#missing\"/><rect fill=\"url(https://evil.example/p)\" stroke=\"url(#dot)\" "
        + "style=\"fill: #1f77b4; background-image: url(https://evil.example)\"/>")
    let values = kept.flatMap { $0.attributes.map(\.1) }
    XCTAssertFalse(values.contains { $0.contains("evil.example") })
    let links = kept.compactMap { $0.attribute("href") ?? $0.attribute("xlink:href") }
    XCTAssertEqual(links.count, 1)
    XCTAssertTrue(links.allSatisfy { $0.hasPrefix("#svgf") && $0.hasSuffix("-dot") })
    XCTAssertEqual(kept.filter { $0.localName == "use" }.count, 1)
  }

  func testRefusesWhatIsNotOneWellFormedSvgDocument() {
    XCTAssertNil(SvgSanitizer.sanitize("<div></div>"))
    XCTAssertNil(SvgSanitizer.sanitize("<svg><rect></svg>"))
  }

  func testRefusesADocumentAboveTheElementLimit() {
    let rects = String(repeating: "<rect/>", count: SvgSanitizer.maxElements + 1)
    XCTAssertNil(SvgSanitizer.sanitize("<svg viewBox=\"0 0 1 1\">\(rects)</svg>"))
  }

  func testIgnoresHugeOrNonFiniteDimensions() {
    for svg in [
      "<svg viewBox=\"0 0 1e100 1\"></svg>",
      "<svg viewBox=\"0 0 inf 1\"></svg>",
      "<svg width=\"100000000000000000000\" height=\"1\"></svg>",
      "<svg viewBox=\"0 0 100000000000000000000 1\" width=\"1e400\" height=\"5\"></svg>",
    ] {
      let result = SvgSanitizer.sanitize(svg)
      XCTAssertNotNil(result, svg)
      XCTAssertNil(result?.width, svg)
      XCTAssertNil(result?.aspectRatio, svg)
    }
    XCTAssertEqual(SvgSanitizer.sanitize("<svg viewBox=\"0 0 200 100\"></svg>")?.aspectRatio, 2)
  }
}

final class HeldFenceTests: XCTestCase {
  func testHoldsBackAnOpenDiagramOrTrailerFenceWhileStreaming() {
    let held = AnswerText.heldFences
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```svg\n<svg>", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```mermaid\nflowchart", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(
      StreamingTail.withholdOpenTail("Look:\n\n```python\nx = 1", held: held, tableHead: true), "Look:\n\n```python\nx = 1")
    let closed = "```svg\n<svg></svg>\n```\nDone"
    XCTAssertEqual(StreamingTail.withholdOpenTail(closed, held: held, tableHead: true), closed)
  }
}

final class FlintFallbackTests: XCTestCase {
  func testFallsBackToCodeForChartsItCannotDraw() {
    let bar = """
      {"data":{"values":[{"month":"Jul","revenue":120}]},\
      "chart_spec":{"chartType":"Bar Chart","encodings":{"x":{"field":"month"},"y":{"field":"revenue"}}}}
      """
    XCTAssertEqual(AnswerChartSpec.parse(bar)?.kind, .bar)
    XCTAssertNil(AnswerChartSpec.parse(bar.replacingOccurrences(of: "Bar Chart", with: "Scatter Plot")))
    XCTAssertNil(AnswerChartSpec.parse("not json"))
    XCTAssertEqual(
      AgentMarkdownParser.parse("```flint\n{\"broken\": true}\n```", rich: true),
      [.code(language: "flint", content: "{\"broken\": true}")])
  }
}

final class ImageExtractionTests: XCTestCase {
  func testSplitsImagesOutOfAParagraph() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("See ![chart](/api/x.png \"t\") here", rich: true),
      [.paragraph("See"), .image(alt: "chart", source: "/api/x.png", link: nil), .paragraph("here")])
  }

  func testLeavesAnImageInsideInlineCodeAsText() {
    let text = "Use `![example](/private.png)` here"
    XCTAssertEqual(AgentMarkdownParser.parse(text, rich: true), [.paragraph(text)])
    XCTAssertEqual(AgentMarkdownParser.parse("Escaped \\![x](/a.png)", rich: true), [.paragraph("Escaped \\![x](/a.png)")])
  }

  func testKeepsTheOuterLinkOfALinkedImage() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("[![logo](/logo.png)](https://example.com/docs)", rich: true),
      [.image(alt: "logo", source: "/logo.png", link: "https://example.com/docs")])
  }

  func testExtractsAnImageInAListItem() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("- Revenue ![chart](/chart.png)\n- Plain", rich: true),
      [
        .list(
          ordered: false,
          items: [
            .init(
              level: 0, ordinal: nil, text: "Revenue",
              children: [.image(alt: "chart", source: "/chart.png", link: nil)]),
            .init(level: 0, ordinal: nil, text: "Plain"),
          ])
      ])
  }
}

final class UserBlocksTests: XCTestCase {
  func fence(_ lead: String, _ payload: String, _ rest: String, nonce: String = "n1") -> String {
    "\(lead) — header line\n<<<UNTRUSTED_ARTIFACT_CONTENT \(nonce)>>>\n\(payload)\n<<<END_UNTRUSTED_ARTIFACT_CONTENT \(nonce)>>>\n\n\(rest)"
  }

  func testSplitsAttachedArtifactsAnUploadLineAndASelectionQuote() {
    let selection = fence("Selection from the document", "{\"quote\":\"Q3 grew\"}", "Why?", nonce: "n2")
    let text = fence(
      "Attached artifacts", "{\"artifacts\":[{\"ref\":\"abc\",\"version\":2,\"title\":\"Q3 report\"}]}",
      "\(selection)\n\n[Attached file: uploads/x/sales.csv — read it from your working directory before answering.]")
    XCTAssertEqual(
      UserBlocks.parse(text),
      UserBlocks(artifacts: ["Q3 report · v2"], files: ["sales.csv"], quote: "Q3 grew", question: "Why?", rewritten: true))
  }

  func testKeepsAForgedOrUnclosedBlockAsPlainText() {
    let forged = "Attached artifacts — x\n<<<UNTRUSTED_ARTIFACT_CONTENT n1>>>\n{\"artifacts\":[]}\nno close"
    let blocks = UserBlocks.parse(forged)
    XCTAssertEqual(blocks.question, forged)
    XCTAssertFalse(blocks.rewritten)
    XCTAssertFalse(blocks.hasChips)
  }
}

final class ReviewRegressionTests: XCTestCase {
  func testAChartThatRepeatsAFieldAcrossChannelsParsesWithoutTrapping() throws {
    let colour = try XCTUnwrap(
      AnswerChartSpec.parse(
        """
        {"data":{"values":[{"region":"CZ","revenue":10},{"region":"DE","revenue":8}]},"chart_spec":\
        {"chartType":"Bar Chart","encodings":{"x":{"field":"region"},"y":{"field":"revenue"},"color":{"field":"region"}}}}
        """))
    XCTAssertEqual(colour.series, ["CZ", "DE"])
    XCTAssertEqual(colour.rows.count, 2)
    let same = AnswerChartSpec.parse(
      """
      {"data":{"values":[{"n":3}]},"chart_spec":{"chartType":"Line Chart","encodings":{"x":{"field":"n"},"y":{"field":"n"}}}}
      """)
    XCTAssertEqual(same?.data, [["n": .number(3), "n_value": .number(3)]])
    let pie = AnswerChartSpec.parse(
      """
      {"data":{"values":[{"n":3}]},"chart_spec":{"chartType":"Pie Chart","encodings":{"size":{"field":"n"},"color":{"field":"n"}}}}
      """)
    XCTAssertEqual(pie?.data, [["n": .text("3"), "n_value": .number(3)]])
    let codes = try XCTUnwrap(
      AnswerChartSpec.parse(
        """
        {"data":{"values":[{"code":"01"},{"code":"1"}]},"chart_spec":\
        {"chartType":"Bar Chart","encodings":{"x":{"field":"code"},"y":{"field":"code"}}}}
        """))
    XCTAssertEqual(codes.data.map { $0["code"] }, [.text("01"), .text("1")])
    XCTAssertEqual(codes.data.map { $0[codes.series[0]] }, [.number(1), .number(1)])
  }

  func testColourGroupsNamedLikeTheCategoryFieldStaySeparateSeries() throws {
    let spec = try XCTUnwrap(
      AnswerChartSpec.parse(
        """
        {"data":{"values":[{"region":"CZ","grp":"region","revenue":10},{"region":"CZ","grp":"region#2","revenue":8},\
        {"region":"CZ","grp":"region_value","revenue":5}]},"chart_spec":{"chartType":"Bar Chart",\
        "encodings":{"x":{"field":"region"},"y":{"field":"revenue"},"color":{"field":"grp"}}}}
        """))
    XCTAssertEqual(Set(spec.series).count, 3)
    XCTAssertFalse(spec.series.contains("region"))
    XCTAssertEqual(spec.series.map(spec.seriesName), ["region", "region#2", "region_value"])
    let row = try XCTUnwrap(spec.data.first)
    XCTAssertEqual(row["region"], .text("CZ"))
    XCTAssertEqual(spec.series.compactMap { row[$0]?.number }, [10, 8, 5])
  }

  func testCopiedChartDataNeutralizesFormulas() {
    XCTAssertEqual(AnswerChartSpec.safeCell("=HYPERLINK(\"x\")"), "'=HYPERLINK(\"x\")")
    XCTAssertEqual(AnswerChartSpec.safeCell("+1"), "'+1")
    XCTAssertEqual(AnswerChartSpec.safeCell("@SUM(A1)"), "'@SUM(A1)")
    XCTAssertEqual(AnswerChartSpec.safeCell("-2"), "'-2")
    XCTAssertEqual(AnswerChartSpec.safeCell("Jul"), "Jul")
    XCTAssertEqual(AnswerChartSpec.safeCell("ok\r=1+1"), "ok =1+1")
    XCTAssertEqual(AnswerChartSpec.safeCell("\r=1+1"), "' =1+1")
  }

  func testANestedSvgViewportIsOnePicture() throws {
    let svg =
      "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 760 400\"><svg viewBox=\"0 0 10 10\" width=\"100\"><g><rect width=\"5\" height=\"5\"/></g></svg ><rect width=\"1\" height=\"1\"/></svg>"
    XCTAssertEqual(SvgFence.document(language: "svg", body: svg), svg)
    XCTAssertTrue(SvgFence.fenceRawSvg("\(svg)\n").hasPrefix("```svg\n"))
    let markup = try XCTUnwrap(SvgSanitizer.sanitize(svg)?.markup)
    let names = try XCTUnwrap(SvgTree.parse(markup)).allElements().map(\.localName)
    XCTAssertEqual(names.filter { $0 == "svg" }.count, 2)
    XCTAssertEqual(names.filter { $0 == "rect" }.count, 2)
    XCTAssertNil(SvgFence.document(language: "svg", body: "<svg viewBox=\"0 0 1 1\"><svg viewBox=\"0 0 1 1\"></svg>"))
    XCTAssertNil(SvgFence.document(language: "svg", body: "<svg><svg></svg bogus></svg>"))
  }

  func testQuotedCodeKeepsItsIndentation() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("> ```python\n> if ready:\n>     run()\n> ```", rich: true),
      [.quoteBlocks([.code(language: "python", content: "if ready:\n    run()")])])
  }
}

final class ToolStepPairingTests: XCTestCase {
  private func step(_ role: String, _ id: String?, _ value: String) -> TranscriptItem {
    TranscriptItem(
      id: "\(role)-\(value)", kind: .activity, role: role, text: role == ToolSteps.callRole ? "tool_\(value)" : "Tool result",
      tags: id.map { [ToolSteps.toolUseTag($0)] } ?? [], raw: .string(value))
  }

  private func steps(_ items: [TranscriptItem]) -> [ToolSteps.Step] {
    guard case .steps(_, let steps)? = ToolSteps.blocks(from: items).first else { return [] }
    return steps
  }

  func testPairsResultsByToolUseIDWhateverTheirOrder() {
    let paired = steps([
      step(ToolSteps.callRole, "A", "a"), step(ToolSteps.resultRole, "B", "b-out"),
      step(ToolSteps.callRole, "B", "b"), step(ToolSteps.resultRole, "A", "a-out"),
    ])
    XCTAssertEqual(paired.map(\.call), [.string("a"), .string("b")])
    XCTAssertEqual(paired.map(\.result), [.string("a-out"), .string("b-out")])
  }

  func testAResultForAnUnknownCallStaysItsOwnStep() {
    let paired = steps([step(ToolSteps.callRole, "A", "a"), step(ToolSteps.resultRole, "X", "x-out")])
    XCTAssertEqual(paired.count, 2)
    XCTAssertNil(paired[0].result)
    XCTAssertNil(paired[1].call)
    XCTAssertEqual(paired[1].result, .string("x-out"))
  }

  func testAResultPairsWithItsCallAcrossTextInTheSameTurn() {
    let text = TranscriptItem(id: "agent-1", kind: .agent, role: "assistant", text: "Looking…")
    let blocks = ToolSteps.blocks(from: [step(ToolSteps.callRole, "A", "a"), text, step(ToolSteps.resultRole, "A", "a-out")])
    XCTAssertEqual(blocks.count, 2)
    guard case .steps(_, let paired) = blocks[0] else { return XCTFail("expected steps first") }
    XCTAssertEqual(paired.map(\.result), [.string("a-out")])
    XCTAssertEqual(blocks[1].id, "agent-1")
  }

  func testAResultPairsWithItsCallAcrossAnApprovalCard() {
    let card = TranscriptItem(id: "card-1", kind: .card, role: "system", text: "")
    let blocks = ToolSteps.blocks(from: [step(ToolSteps.callRole, "A", "a"), card, step(ToolSteps.resultRole, "A", "a-out")])
    XCTAssertEqual(blocks.count, 2)
    guard case .steps(_, let paired) = blocks[0] else { return XCTFail("expected steps first") }
    XCTAssertEqual(paired.map(\.result), [.string("a-out")])
  }

  func testAnIDDoesNotPairAcrossTurns() {
    let user = TranscriptItem(id: "user-1", kind: .user, role: "user", text: "Next")
    let blocks = ToolSteps.blocks(from: [step(ToolSteps.callRole, "A", "a"), user, step(ToolSteps.resultRole, "A", "a-out")])
    XCTAssertEqual(blocks.count, 3)
    guard case .steps(_, let first) = blocks[0], case .steps(_, let last) = blocks[2] else {
      return XCTFail("expected two step blocks")
    }
    XCTAssertNil(first[0].result)
    XCTAssertEqual(last.map(\.result), [.string("a-out")])
  }

  func testAnUntaggedCallWithoutArgumentsStillTakesTheNextResult() {
    let call = TranscriptItem(id: "call", kind: .activity, role: ToolSteps.callRole, text: "catalog", raw: nil)
    let paired = steps([call, step(ToolSteps.resultRole, nil, "out")])
    XCTAssertEqual(paired.count, 1)
    XCTAssertNil(paired[0].call)
    XCTAssertEqual(paired[0].result, .string("out"))
  }

  func testFramesWithoutIDsStillPairByAdjacency() {
    let paired = steps([step(ToolSteps.callRole, nil, "a"), step(ToolSteps.resultRole, nil, "a-out")])
    XCTAssertEqual(paired.count, 1)
    XCTAssertEqual(paired[0].result, .string("a-out"))
  }
}
