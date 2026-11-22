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

  func testLeavesSvgInsideAnotherFenceAlone() {
    let text = "```html\n<p>x</p>\n\n<svg viewBox=\"0 0 1 1\"></svg>\n\n```\n"
    XCTAssertEqual(SvgFence.fenceRawSvg(text), text)
  }

  func testPicksAFenceLongerThanAnyBacktickRunInTheBody() {
    let svg = "<svg viewBox=\"0 0 1 1\"><text>```x</text></svg>"
    XCTAssertTrue(SvgFence.fenceRawSvg("\(svg)\n").hasPrefix("````svg\n"))
  }
}

final class SvgFenceDocumentTests: XCTestCase {
  func testAcceptsOneDocumentInAnSvgXmlOrHtmlFence() {
    let svg = "<svg viewBox=\"0 0 10 10\"><rect width=\"10\" height=\"10\"/></svg>"
    XCTAssertEqual(SvgFence.document(language: "svg", body: svg), svg)
    XCTAssertEqual(SvgFence.document(language: "XML", body: "<?xml version=\"1.0\"?>\n<!-- c -->\n\(svg)\n"), svg)
    XCTAssertEqual(SvgFence.document(language: "html", body: svg), svg)
  }

  func testRefusesEverythingElse() {
    let svg = "<svg viewBox=\"0 0 10 10\"></svg>"
    XCTAssertNil(SvgFence.document(language: "js", body: svg))
    XCTAssertNil(SvgFence.document(language: nil, body: svg))
    XCTAssertNil(SvgFence.document(language: "svg", body: "Look: \(svg)"))
    XCTAssertNil(SvgFence.document(language: "svg", body: svg + svg))
    XCTAssertNil(SvgFence.document(language: "svg", body: "<svg viewBox=\"0 0 10 10\"><rect/>"))
    XCTAssertNil(SvgFence.document(language: "svg", body: "<svg-chart></svg-chart>"))
  }

  func testParserTurnsOnlyAQualifyingFenceIntoAPicture() {
    let markdown = "```svg\n<svg viewBox=\"0 0 1 1\"></svg>\n```\n\n```xml\n<config/>\n```"
    XCTAssertEqual(
      AgentMarkdownParser.parse(markdown, rich: true),
      [.svg("<svg viewBox=\"0 0 1 1\"></svg>"), .code(language: "xml", content: "<config/>")])
    XCTAssertEqual(
      AgentMarkdownParser.parse(markdown).first,
      .code(language: "svg", content: "<svg viewBox=\"0 0 1 1\"></svg>"))
  }
}

final class SvgSanitizerTests: XCTestCase {
  func sanitized(_ inner: String, mode: SvgSanitizer.Mode = .fence) -> String {
    let svg =
      "<svg xmlns=\"http://www.w3.org/2000/svg\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" viewBox=\"0 0 200 100\" width=\"200\" height=\"100\">\(inner)</svg>"
    guard let result = SvgSanitizer.sanitize(svg, mode: mode) else {
      XCTFail("the document did not parse")
      return ""
    }
    return result.markup
  }

  func testDropsScriptsForeignObjectsStylesAndAnimation() {
    let markup = sanitized(
      "<script>window.pwned = 1</script><foreignObject><div>x</div></foreignObject><style>*{}</style>"
        + "<rect width=\"1\" height=\"1\"><animate attributeName=\"x\" to=\"9\"/><set attributeName=\"y\" to=\"1\"/></rect>")
    XCTAssertFalse(markup.contains("script"))
    XCTAssertFalse(markup.lowercased().contains("foreignobject"))
    XCTAssertFalse(markup.contains("<style"))
    XCTAssertFalse(markup.contains("animate"))
    XCTAssertFalse(markup.contains("<set"))
    XCTAssertTrue(markup.contains("<rect"))
  }

  func testDropsEventHandlersAndElementsOutsideTheSvgProfile() {
    let markup = sanitized("<g onload=\"x()\" onClick=\"y()\"><iframe src=\"https://evil.example\"></iframe><circle r=\"2\"/></g>")
    XCTAssertFalse(markup.lowercased().contains("onload"))
    XCTAssertFalse(markup.lowercased().contains("onclick"))
    XCTAssertFalse(markup.contains("iframe"))
    XCTAssertTrue(markup.contains("<circle"))
  }

  func testKeepsOnlyFragmentLinksAndScopesThem() {
    let markup = sanitized(
      "<defs><rect id=\"dot\" width=\"1\" height=\"1\"/></defs><use href=\"#dot\"/>"
        + "<a href=\"https://evil.example\"><text>x</text></a><image xlink:href=\"https://evil.example/i.png\"/>"
        + "<use href=\"#missing\"/><rect fill=\"url(https://evil.example/p)\" stroke=\"url(#dot)\"/>")
    XCTAssertFalse(markup.contains("evil.example"))
    XCTAssertFalse(markup.contains("#missing"))
    XCTAssertTrue(markup.range(of: "id=\"svgf[a-z0-9]+-dot\"", options: .regularExpression) != nil)
    XCTAssertTrue(markup.range(of: "<use href=\"#svgf[a-z0-9]+-dot\">", options: .regularExpression) != nil)
    XCTAssertTrue(markup.range(of: "stroke=\"url\\(#svgf[a-z0-9]+-dot\\)\"", options: .regularExpression) != nil)
  }

  func testFiltersInlineStyleToSafeDeclarations() {
    let markup = sanitized("<rect style=\"fill: #1f77b4; background-image: url(https://evil.example); position: fixed\"/>")
    XCTAssertTrue(markup.contains("style=\"fill: #1f77b4\""))
    XCTAssertFalse(markup.contains("evil.example"))
    XCTAssertFalse(markup.contains("position"))
  }

  func testDiagramModeKeepsThemeVariablesButNotUrls() {
    let markup = sanitized("<rect style=\"--_bg: var(--pele-bg,#fff); rx: var(--_r); fill: url(https://evil.example)\"/>", mode: .diagram)
    XCTAssertTrue(markup.contains("--_bg: var(--pele-bg,#fff)"))
    XCTAssertTrue(markup.contains("rx: var(--_r)"))
    XCTAssertFalse(markup.contains("evil.example"))
  }

  func testMakesTheRootResponsiveAndReportsItsShape() {
    let result = SvgSanitizer.sanitize("<svg viewBox=\"0 0 200 100\" width=\"200\" height=\"100\" style=\"max-width: 10px\"></svg>")
    XCTAssertEqual(result?.aspectRatio, 2)
    XCTAssertEqual(result?.width, 200)
    XCTAssertTrue(result?.markup.contains("width=\"100%\"") ?? false)
    XCTAssertFalse(result?.markup.contains("height=\"100\"") ?? true)
    XCTAssertTrue(result?.markup.contains("max-width: 200px") ?? false)
  }

  func testRefusesWhatIsNotOneWellFormedSvgDocument() {
    XCTAssertNil(SvgSanitizer.sanitize("<div></div>"))
    XCTAssertNil(SvgSanitizer.sanitize("<svg><rect></svg>"))
  }
}

final class AnswerChartSpecTests: XCTestCase {
  static let bar = """
    {"data":{"values":[{"month":"Jul","revenue":120},{"month":"Aug","revenue":90}]},\
    "semantic_types":{"month":"Category","revenue":"Amount"},\
    "chart_spec":{"chartType":"Bar Chart","title":"Revenue per month",\
    "encodings":{"x":{"field":"month"},"y":{"field":"revenue"}}}}
    """

  func testReadsASingleSeriesBarChart() throws {
    let spec = try XCTUnwrap(AnswerChartSpec.parse(Self.bar))
    XCTAssertEqual(spec.kind, .bar)
    XCTAssertEqual(spec.title, "Revenue per month")
    XCTAssertEqual(spec.xKey, "month")
    XCTAssertEqual(spec.series, ["revenue"])
    XCTAssertEqual(spec.unit, .amount)
    XCTAssertEqual(
      spec.data, [["month": .text("Jul"), "revenue": .number(120)], ["month": .text("Aug"), "revenue": .number(90)]])
    XCTAssertEqual(spec.meta, "Month · 2 points")
  }

  func testPivotsAColourChannelIntoSeries() throws {
    let spec = try XCTUnwrap(
      AnswerChartSpec.parse(
        """
        {"data":{"values":[{"month":"Jul","region":"CZ","revenue":10},{"month":"Jul","region":"DE","revenue":8},\
        {"month":"Aug","region":"CZ","revenue":12}]},"chart_spec":{"chartType":"Line Chart",\
        "encodings":{"x":{"field":"month"},"y":{"field":"revenue"},"color":{"field":"region"}}}}
        """))
    XCTAssertEqual(spec.kind, .line)
    XCTAssertEqual(spec.series, ["CZ", "DE"])
    XCTAssertEqual(
      spec.data,
      [["month": .text("Jul"), "CZ": .number(10), "DE": .number(8)], ["month": .text("Aug"), "CZ": .number(12)]])
    XCTAssertEqual(spec.columns, ["month", "region", "revenue"])
  }

  func testReadsAPieFromSizeAndColour() throws {
    let spec = try XCTUnwrap(
      AnswerChartSpec.parse(
        """
        {"data":{"values":[{"engine":"Snowflake","rows":7},{"engine":"BigQuery","rows":3}]},\
        "semantic_types":{"rows":"Percentage"},"chart_spec":{"chartType":"Pie Chart",\
        "encodings":{"size":{"field":"rows"},"color":{"field":"engine"}}}}
        """))
    XCTAssertEqual(spec.kind, .pie)
    XCTAssertEqual(spec.xKey, "engine")
    XCTAssertEqual(spec.series, ["rows"])
    XCTAssertEqual(spec.unit, .percent)
    XCTAssertEqual(spec.meta, "2 slices")
  }

  func testFallsBackForChartTypesItCannotDrawAndBrokenJson() {
    XCTAssertNil(AnswerChartSpec.parse(Self.bar.replacingOccurrences(of: "Bar Chart", with: "Scatter Plot")))
    XCTAssertNil(AnswerChartSpec.parse("not json"))
    XCTAssertNil(AnswerChartSpec.parse("{\"broken\": true}"))
    XCTAssertEqual(
      AgentMarkdownParser.parse("```flint\n{\"broken\": true}\n```", rich: true),
      [.code(language: "flint", content: "{\"broken\": true}")])
  }
}

final class RichMarkdownTests: XCTestCase {
  func testReadsTaskListItems() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("- [ ] Draft\n- [x] Review\n- Plain", rich: true),
      [
        .list(
          ordered: false,
          items: [
            .init(level: 0, ordinal: nil, text: "Draft", checked: false),
            .init(level: 0, ordinal: nil, text: "Review", checked: true),
            .init(level: 0, ordinal: nil, text: "Plain"),
          ])
      ])
    XCTAssertEqual(
      AgentMarkdownParser.parse("- [ ] Draft"),
      [.list(ordered: false, items: [.init(level: 0, ordinal: nil, text: "[ ] Draft")])])
  }

  func testKeepsParagraphsAndCodeInsideAListItem() {
    let markdown = "1. Step one\n\n   Details\n\n   ```sql\n   select 1\n   ```\n2. Step two\n\n3. Three"
    XCTAssertEqual(
      AgentMarkdownParser.parse(markdown, rich: true),
      [
        .list(
          ordered: true,
          items: [
            .init(
              level: 0, ordinal: 1, text: "Step one",
              children: [.paragraph("Details"), .code(language: "sql", content: "select 1")]),
            .init(level: 0, ordinal: 2, text: "Step two"),
            .init(level: 0, ordinal: 3, text: "Three"),
          ])
      ])
  }

  func testKeepsNestedItemsWithTheirLevel() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("1. One\n   - a\n   - b\n2. Two", rich: true),
      [
        .list(
          ordered: true,
          items: [
            .init(level: 0, ordinal: 1, text: "One"),
            .init(level: 1, ordinal: nil, text: "a"),
            .init(level: 1, ordinal: nil, text: "b"),
            .init(level: 0, ordinal: 2, text: "Two"),
          ])
      ])
  }

  func testReadsAMultiParagraphQuote() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("> First\n>\n> Second", rich: true), [.quoteBlocks([.paragraph("First"), .paragraph("Second")])])
    XCTAssertEqual(AgentMarkdownParser.parse("> Only", rich: true), [.quote("Only")])
  }

  func testSplitsImagesOutOfAParagraph() {
    XCTAssertEqual(
      AgentMarkdownParser.parse("See ![chart](/api/x.png \"t\") and [![logo](https://x.test/l.png)](https://x.test)", rich: true),
      [
        .paragraph("See"), .image(alt: "chart", source: "/api/x.png"), .paragraph("and"),
        .image(alt: "logo", source: "https://x.test/l.png"),
      ])
  }
}

final class AnswerTextTests: XCTestCase {
  func testStripsEveryTrailerFence() {
    let text = """
      Answer.

      ```sources
      table: orders
      ```

      ```run_report
      {"ok": true}
      ```

      ```setup_choices
      - a
      ```

      ```settings_change
      {}
      ```

      ```builder_patch
      {}
      ```
      """
    XCTAssertEqual(TrailerFences.strip(text), "Answer.")
  }

  func testKeepsAnUnclosedTrailerAndOrdinaryFences() {
    XCTAssertEqual(TrailerFences.strip("A\n\n```sql\nselect 1\n```\n"), "A\n\n```sql\nselect 1\n```")
    XCTAssertEqual(TrailerFences.strip("A\n```sources\ntable: x"), "A\n```sources\ntable: x")
  }

  func testHoldsBackAnOpenDiagramOrTrailerFenceWhileStreaming() {
    let held = AnswerText.heldFences
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```svg\n<svg>", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```mermaid\nflowchart", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```next_actions\n- a", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n``", held: held, tableHead: true), "Look:\n\n``")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Look:\n\n```", held: held, tableHead: true), "Look:\n\n")
    XCTAssertEqual(
      StreamingTail.withholdOpenTail("Look:\n\n```python\nx = 1", held: held, tableHead: true), "Look:\n\n```python\nx = 1")
    let closed = "```svg\n<svg></svg>\n```\nDone"
    XCTAssertEqual(StreamingTail.withholdOpenTail(closed, held: held, tableHead: true), closed)
  }

  func testHoldsBackATableHeadUntilItsDelimiterRow() {
    XCTAssertEqual(StreamingTail.withholdOpenTail("Hi\n| a | b |", held: [], tableHead: true), "Hi\n")
    XCTAssertEqual(StreamingTail.withholdOpenTail("Hi\n| a | b |\n|--", held: [], tableHead: true), "Hi\n")
    let table = "| a | b |\n|---|---|\n| 1 | 2 |"
    XCTAssertEqual(StreamingTail.withholdOpenTail(table, held: [], tableHead: true), table)
  }

  func testRepairsAnIconTokenClosedWithBoldMarkers() {
    XCTAssertEqual(IconTokens.repair("### `icon:list-checks** Co zbývá"), "### `icon:list-checks` Co zbývá")
    XCTAssertEqual(IconTokens.repair("```\n`icon:x** y\n```"), "```\n`icon:x** y\n```")
  }

  func testPreparedAnswerFencesRawSvgOnlyWhenAsked() {
    let svg = "<svg viewBox=\"0 0 1 1\"></svg>"
    XCTAssertTrue(AnswerText.prepared("\(svg)\n", streaming: false).hasPrefix("```svg\n"))
    XCTAssertEqual(AnswerText.prepared(svg, streaming: false, rawSvg: false), svg)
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

  func testShowsADayItemAsAChip() {
    let issue = "{\"kind\":\"issue\",\"key\":\"TEAG-1\",\"title\":\"Fix it\",\"url\":\"https://linear.example.com/1\"}"
    let blocks = UserBlocks.parse(fence("About an item from the person's day", issue, "What is blocking this?"))
    XCTAssertEqual(blocks.about, .init(kind: "issue", label: "TEAG-1 · Fix it", url: "https://linear.example.com/1"))
    XCTAssertEqual(blocks.question, "What is blocking this?")
    let unknown = fence("About an item from the person's day", "{\"kind\":\"email\",\"title\":\"Hi\"}", "Hello")
    XCTAssertNil(UserBlocks.parse(unknown).about)
  }

  func testDropsTheWorkflowWorkingCopy() {
    let copy = "{\"artifact_id\":\"wf-1\",\"base_version\":3,\"yaml\":\"workflow: watch\\n\"}"
    let blocks = UserBlocks.parse(fence("From the workflow's diagram editor", copy, "Rename it"))
    XCTAssertEqual(blocks.question, "Rename it")
    XCTAssertFalse(blocks.rewritten)
  }

  func testReadsAnAskContextLine() {
    let blocks = UserBlocks.parse("About the table “Orders” (table id: in.c-main.orders)\n\nHow many?")
    XCTAssertEqual(blocks.askContext, .init(kind: "table", label: "Orders", id: "in.c-main.orders"))
    XCTAssertEqual(blocks.question, "How many?")
  }
}

final class ActivityLabelTests: XCTestCase {
  func testNamesTheToolBeingPrepared() {
    XCTAssertEqual(ActivityLabel.label(kind: "tool_input", tool: "mcp__agnes__query"), "Looking up data…")
    XCTAssertEqual(ActivityLabel.label(kind: "tool_input", tool: "mcp__linear__list_issues"), "Listing issues…")
    XCTAssertEqual(ActivityLabel.label(kind: "tool_input", tool: "WebSearch"), "Searching the web…")
    XCTAssertEqual(ActivityLabel.label(kind: "tool_input", tool: "mcp__x__frobnicate"), "Using Frobnicate…")
  }

  func testFallsBackToThinking() {
    XCTAssertEqual(ActivityLabel.label(kind: "tool_input", tool: "Bash"), "Thinking…")
    XCTAssertEqual(ActivityLabel.label(kind: "tool_input", tool: "mcp__agnes__server_info"), "Thinking…")
    XCTAssertEqual(ActivityLabel.label(kind: "compacting", tool: nil), "Thinking…")
    XCTAssertEqual(ActivityLabel.label(kind: nil, tool: nil), "Thinking…")
  }
}
