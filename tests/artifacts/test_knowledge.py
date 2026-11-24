from app.artifacts import knowledge


def _headings(doc: str, addressable: bool = False) -> list[dict]:
    from src.artifacts.sections import build_rows, outline_of

    outline = outline_of(doc.encode("utf-8"), "markdown", {"math": False})
    return knowledge.headings_of(build_rows(outline, [], None, "ap_x", 1, True), addressable)


def test_outline_skips_headings_inside_a_longer_fence_that_holds_a_shorter_one():
    doc = "# Real\n````md\n```python\nx\n```\n# Not a heading\n````\n## Second\n~~~\n# no\n~~~\n### Third ###\n"
    assert [h["text"] for h in _headings(doc)] == ["Real", "Second", "Third"]


def test_outline_counts_indented_underlined_and_hash_ending_headings_but_not_a_thematic_break():
    doc = "   ## Revenue\n\nCosts\n-----\n# C#\n\ntext\n\n---\n- item\n---\n#hashtag\n"
    headings = _headings(doc)
    assert [(h["level"], h["text"]) for h in headings] == [(2, "Revenue"), (2, "Costs"), (1, "C#")]
    assert doc[headings[1]["offset"] :].startswith("Costs")


def test_underlined_headings_are_plain_text_and_join_continuation_lines_and_empty_ones_are_skipped():
    doc = "*Revenue*\n---------\n\nRevenue\nby region\n=========\n\n#hashtag\n---\n\n***\n#\nCosts\n-----\n"
    assert [(h["level"], h["text"]) for h in _headings(doc)] == [
        (2, "Revenue"),
        (1, "Revenue by region"),
        (2, "#hashtag"),
        (2, "Costs"),
    ]


def test_offsets_count_characters_so_a_czech_heading_slices_the_source_where_it_starts():
    doc = "Úvod pro čtenáře\n\n# Příjmy za čtvrtletí\n\nŽluťoučký kůň úpěl.\n\n## Náklady **řízení**\n\nText.\n"
    headings = _headings(doc, addressable=True)
    assert [(h["level"], h["text"]) for h in headings] == [(1, "Příjmy za čtvrtletí"), (2, "Náklady řízení")]
    assert doc[headings[0]["offset"] :].startswith("# Příjmy za čtvrtletí")
    assert doc[headings[1]["offset"] :].startswith("## Náklady **řízení**")
    assert headings[1]["offset"] != len(doc[: headings[1]["offset"]].encode("utf-8"))
    assert headings[1]["parent_id"] == headings[0]["id"] and headings[0]["parent_id"] is None
    assert all("id" not in h and "parent_id" not in h for h in _headings(doc))


def test_the_whole_bundle_stays_within_max_chars_even_with_oversized_metadata(monkeypatch):
    class Repo:
        @staticmethod
        def list_versions(aid):
            return [{"number": n, "note": "n" * 450} for n in range(40, 0, -1)]

    class Decisions:
        @staticmethod
        def list_decisions(actor, artifact_id):
            rows = [
                {
                    "id": f"d{i}",
                    "title": "t" * 200,
                    "outcome": "accepted",
                    "statement": "s" * 900,
                    "superseded": i % 3 == 0,
                }
                for i in range(30)
            ]
            return {"data": rows}

    class Svc:
        repo = Repo()
        decisions = Decisions()

        def head_summary(self, pub):
            return {"head_summary": "\t" * 1999, "head_keywords": ["k" * 40] * 20}

        def reader_urls(self, pub):
            return {"url": "https://reader.example/p/abc"}

        def list_comments(self, actor, artifact_id, all_pages=False):
            rows = [
                {"id": f"c{i}", "status": "open" if i % 2 else "addressed", "body": "b" * 900, "created_at": str(i)}
                for i in range(60)
            ]
            return {"scope": "all", "counts": {}, "data": rows}

    monkeypatch.setattr(
        knowledge,
        "_outline_block",
        lambda svc, pub, actor: (
            {"version": 1, "representation": "markdown", "total_chars": 10},
            [{"level": 2, "text": "h" * 80, "offset": i} for i in range(200)],
        ),
    )
    monkeypatch.setattr(
        knowledge, "_comment_item", lambda svc, pub, r: {"id": r["id"], "body": r["body"][:500], "body_truncated": True}
    )
    monkeypatch.setattr(knowledge.links_view, "visible_links", lambda repo, user, aid: {})
    monkeypatch.setattr(
        knowledge.links_view, "public_links", lambda links: {"related": [{"id": "x" * 24, "title": "t" * 100}] * 30}
    )
    pub = {"id": "abc", "title": "T" * 500, "head_version": 40, "data_mode": "none"}
    space = {
        "pages": [
            {"id": str(n), "title": "p" * 500, "head_version": 1, "mcp": "read", "cli": "read"} for n in range(80)
        ],
        "space": {
            "is_space": True,
            "partial": True,
            "index_error": "space_index_too_large",
            "members": [{"id": str(n), "title": "m" * 500, "mcp": "read", "cli": "read"} for n in range(80)],
        },
    }
    for max_chars in (5_000, 8_000, 30_000):
        bundle = knowledge.build(Svc(), None, pub, "read", {}, max_chars=max_chars, space=space)
        assert knowledge._size(bundle) <= max_chars
        assert bundle["space"]["partial"]
        assert bundle["space"]["index_error"] == "space_index_too_large"
        assert any(o["section"] == "space.members" and o["reason"] == "cap" for o in bundle["omitted"])
        assert any(o["section"] == "space.members" for o in bundle["omitted"])
        assert any(o["section"] == "artifact.head_summary" for o in bundle["omitted"])
    roomy = knowledge.build(Svc(), None, pub, "read", {}, max_chars=200_000, space=space)
    assert roomy["versions"]["data"] and roomy["outline"]["headings"]
    assert roomy["space"]["index_error"] == "space_index_too_large"
    assert any(o["section"] == "versions.note" for o in roomy["omitted"])


def test_a_retry_pass_does_not_charge_already_kept_items_twice(monkeypatch):
    class Svc:
        class repo:
            @staticmethod
            def list_versions(aid):
                return []

        class decisions:
            @staticmethod
            def list_decisions(actor, artifact_id):
                return {"data": []}

        def head_summary(self, pub):
            return {"head_summary": None, "head_keywords": []}

        def reader_urls(self, pub):
            return {"url": None}

        def list_comments(self, actor, artifact_id, all_pages=False):
            return {"scope": "all", "counts": {}, "data": []}

    headings = [{"level": 1, "text": "A", "offset": i} for i in range(6_000)]
    monkeypatch.setattr(
        knowledge,
        "_outline_block",
        lambda svc, pub, actor: ({"version": 1, "representation": "markdown", "total_chars": 1}, headings),
    )
    monkeypatch.setattr(knowledge.links_view, "visible_links", lambda repo, user, aid: {})
    monkeypatch.setattr(knowledge.links_view, "public_links", lambda links: {})
    bundle = knowledge.build(Svc(), None, {"id": "abc", "head_version": 1}, "read", {}, max_chars=200_000)
    assert knowledge._size(bundle) <= 200_000
    assert len(bundle["outline"]["headings"]) > 4_000
