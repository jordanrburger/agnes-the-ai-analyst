from __future__ import annotations

import contextlib
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.artifacts import transfer
from src.knowledge_import import bundle, confluence_client, convert, plan, run, source
from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError, api_base
from tests.knowledge_import_site import FakeSite

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x01" * 24
PDF = b"%PDF-1.4 report"
LIMITS = plan.Limits(9999, 100000, 10**9, 5000, 10**10, 30)
TRANSFER = transfer.TransferLimits(max_transfer_bytes=50 << 20, max_file_bytes=5 << 20)
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def img(version, name="diagram.png"):
    return (
        f'<p><img class="confluence-embedded-image" src="/wiki/download/attachments/20/{name}?version={version}&amp;api=v2" '
        f'data-linked-resource-type="attachment" data-linked-resource-id="1" '
        f'data-linked-resource-version="{version}"></p>'
    )


@pytest.fixture
def site(monkeypatch):
    fake = FakeSite()
    monkeypatch.setattr(confluence_client, "_send", fake)
    monkeypatch.setattr(confluence_client, "_stream", fake.stream_factory())
    return fake


@pytest.fixture
def client(site):
    return ConfluenceClient(
        base=api_base(auth_kind="oauth", cloud_id="cloud-1", site_url=None),
        authorization=lambda: "Bearer AT1",
        sleep=lambda seconds: None,
    )


def env_for(client, *, strip=False):
    return bundle.BuildEnv(
        client=client,
        users=source.UserNames(client),
        cloud_id="cloud-1",
        site_url="https://acme.atlassian.net",
        space_key="ENG",
        space_name="Engineering",
        strip_macros=strip,
        limits=TRANSFER,
        max_assets=5000,
        max_asset_bytes_total=10 << 30,
        exported_at=NOW,
        tick=lambda: None,
    )


def seed_guide(site):
    site.add_page(
        "10",
        "Home",
        versions=[
            {
                "number": 1,
                "createdAt": "2024-01-01T00:00:00Z",
                "authorId": "u1",
                "body": "<p>Welcome</p>",
                "storage": "",
            }
        ],
    )
    site.add_page(
        "20",
        "Guide",
        parent="10",
        versions=[
            {
                "number": 1,
                "createdAt": "2024-02-01T00:00:00Z",
                "authorId": "u1",
                "message": "first",
                "body": "<p>Old text with common words common words.</p>" + img(1),
                "storage": "<p>old</p>",
            },
            {
                "number": 2,
                "createdAt": "2024-04-01T00:00:00Z",
                "authorId": "u2",
                "body": "<p>The unique phrase stays. Some common words, more common words.</p>" + img(2),
                "storage": "<p>new</p>",
            },
        ],
    )
    site.add_page("21", "Child", parent="20", body="<p>child</p>")
    site.add_page("22", "Grandchild", parent="21", body="<p>grandchild</p>")
    site.attachments["20"] = [
        {
            "id": "att1",
            "title": "diagram.png",
            "mediaType": "image/png",
            "versions": [
                {"number": 1, "createdAt": "2024-01-15T00:00:00Z", "bytes": PNG},
                {"number": 2, "createdAt": "2024-03-15T00:00:00Z", "bytes": PNG2},
            ],
        },
        {
            "id": "att2",
            "title": "report.pdf",
            "mediaType": "application/pdf",
            "versions": [{"number": 1, "createdAt": "2024-03-01T00:00:00Z", "bytes": PDF}],
        },
    ]
    site.labels["20"] = ["Roadmap", "team"]
    site.comments["20"] = [
        {
            "id": "c1",
            "kind": "inline",
            "createdAt": "2024-02-02T00:00:00Z",
            "body": "<p>nice</p>",
            "selection": "unique phrase",
            "page": "20",
        },
        {
            "id": "c2",
            "kind": "inline",
            "createdAt": "2024-02-03T00:00:00Z",
            "body": "<p>which?</p>",
            "selection": "common words",
            "page": "20",
        },
        {
            "id": "c3",
            "kind": "inline",
            "createdAt": "2024-02-04T00:00:00Z",
            "body": "<p>done long ago</p>",
            "selection": "unique phrase",
            "resolution": "resolved",
            "resolvedAt": "2023-01-01T00:00:00Z",
            "page": "20",
        },
        {
            "id": "c4",
            "kind": "inline",
            "createdAt": "2024-02-05T00:00:00Z",
            "body": "<p>fixed</p>",
            "selection": "unique phrase",
            "resolution": "resolved",
            "resolvedAt": "2024-04-02T00:00:00Z",
            "page": "20",
        },
        {"id": "c5", "kind": "footer", "createdAt": "2024-02-06T00:00:00Z", "body": "<p>footer</p>", "page": "20"},
        {
            "id": "c6",
            "kind": "footer",
            "createdAt": "2024-02-07T00:00:00Z",
            "body": "<p>reply</p>",
            "page": "20",
            "parent": "c5",
            "author": "u1",
        },
    ]


def build(client, tmp_path, members=("20", "21", "22"), root="20", strip=False):
    tree = source.read_tree(client, "1")
    planned = plan.PlannedArtifact(
        root, 0, 0, tree.nodes[root].title, tuple(members), plan.export_id("cloud-1", root, 0)
    )
    out = tmp_path / "bundle.zip"
    built = bundle.build_bundle(env_for(client, strip=strip), planned, tree.nodes, str(out), str(tmp_path))
    return built, transfer.validate_archive(built.path, TRANSFER)


def test_conversion_keeps_table_status_code_and_rewrites_images_and_attachment_links():
    index = convert.AttachmentIndex(
        [
            convert.AttachmentMeta(
                "att10", "diagram.png", ((1, datetime(2025, 1, 1, tzinfo=UTC)), (2, datetime(2025, 6, 1, tzinfo=UTC)))
            )
        ]
    )
    shas = {("att10", 1): "a" * 64, ("att10", 2): "b" * 64}
    body = (
        '<table class="confluenceTable"><tr><th data-highlight-colour="#ff0000">H</th></tr>'
        '<tr><td><span class="status-macro aui-lozenge-success">DONE</span></td></tr></table>'
        '<div class="code panel"><pre>x = 1 &lt; 2</pre></div>'
        '<p><img src="/wiki/download/attachments/1/diagram.png?version=2" data-linked-resource-type="attachment" '
        'data-linked-resource-id="10" data-linked-resource-version="2"></p>'
        '<p><a href="/wiki/download/attachments/1/diagram.png">by date</a></p>'
        '<p><img src="https://remote.example/pic.png" alt="remote"></p>'
        '<script>alert(1)</script><a href="javascript:alert(1)">x</a>'
    )
    out = convert.convert_body(
        body,
        site_base="https://acme.atlassian.net",
        index=index,
        shas=shas,
        when=datetime(2025, 3, 1, tzinfo=UTC),
        strip_macros=False,
        source_url="https://acme.atlassian.net/wiki/x",
        page_id="1",
        cloud_id="cloud-1",
    )
    assert 'style="background:#ff0000"' in out.body
    assert "status-macro" in out.body and "<pre>x = 1 &lt; 2</pre>" in out.body
    assert f'src="agnes-asset:{"b" * 64}"' in out.body
    assert f'href="agnes-asset:{"a" * 64}"' in out.body
    assert out.refs == {("att10", 2): False, ("att10", 1): True}
    assert "<script" not in out.body and "javascript:" not in out.body
    assert 'src="https://remote.example' not in out.body and 'href="https://remote.example/pic.png"' in out.body


def shape(result):
    return [(a.root_id, a.role, a.members, a.parent_key, a.position) for a in result.artifacts]


def pages(prefix, count, parent):
    return {
        f"{prefix}{n}": plan.Node(f"{prefix}{n}", "page", f"{prefix} {n:04d}", parent, position=n) for n in range(count)
    }


def plan_of(nodes, **options):
    return plan.build_plan(
        nodes, {k: False for k in nodes}, home_id=options.pop("home_id", "1"), cloud_id="c", limits=LIMITS, **options
    )


def test_the_space_has_its_home_page_as_hub_and_each_child_is_an_artifact_with_folders_transparent():
    nodes = {
        "1": plan.Node("1", "page", "Home", None),
        "2": plan.Node("2", "page", "Top", "1"),
        "3": plan.Node("3", "folder", "Folder", "1"),
        "4": plan.Node("4", "page", "In folder", "3"),
        "5": plan.Node("5", "page", "Child", "2"),
        "6": plan.Node("6", "page", "Under child", "5"),
        "7": plan.Node("7", "page", "Under folder in page", "5"),
    }
    result = plan_of(nodes)
    assert shape(result) == [
        ("1", "space", ("1",), None, 0),
        ("4", "artifact", ("4",), "1:0", 0),
        ("2", "artifact", ("2", "5", "6", "7"), "1:0", 1),
    ]
    assert result.skipped == [] and result.strip_macros is False and result.refused is None
    assert result.artifacts[0].export_id == plan.export_id("c", "1", 0)
    plan.validate(result.artifacts, max_depth=3)


def test_the_rule_by_size_makes_an_artifact_up_to_the_limit_and_a_nested_space_over_it_and_repeats():
    nodes = {"1": plan.Node("1", "page", "Home", None)}
    nodes["a"] = plan.Node("a", "page", "A single", "1", position=0)
    nodes["b"] = plan.Node("b", "page", "B pair", "1", position=1)
    nodes["b1"] = plan.Node("b1", "page", "B child", "b")
    nodes["c"] = plan.Node("c", "page", "C hundred", "1", position=2)
    nodes.update(pages("c", 99, "c"))
    nodes["d"] = plan.Node("d", "page", "D over", "1", position=3)
    nodes["d1"] = plan.Node("d1", "page", "D leaf", "d", position=0)
    nodes["d2"] = plan.Node("d2", "page", "D hundred", "d", position=1)
    nodes.update(pages("e", 99, "d2"))
    nodes["f"] = plan.Node("f", "page", "F over", "1", position=4)
    nodes["g"] = plan.Node("g", "page", "G over", "f", position=0)
    nodes.update(pages("h", 100, "g"))
    result = plan_of(nodes)
    plan.validate(result.artifacts, max_depth=3)
    by_root = {a.root_id: a for a in result.artifacts}
    assert (by_root["a"].role, len(by_root["a"].members), by_root["a"].parent_key) == ("artifact", 1, "1:0")
    assert (by_root["b"].role, by_root["b"].members) == ("artifact", ("b", "b1"))
    assert (by_root["c"].role, len(by_root["c"].members)) == ("artifact", 100)
    assert (by_root["d"].role, by_root["d"].members, by_root["d"].parent_key) == ("space", ("d",), "1:0")
    assert (by_root["d1"].parent_key, by_root["d1"].position) == ("d:0", 0)
    assert (by_root["d2"].role, len(by_root["d2"].members), by_root["d2"].parent_key) == ("artifact", 100, "d:0")
    assert (by_root["f"].role, by_root["f"].members) == ("space", ("f",))
    assert (by_root["g"].role, by_root["g"].members, by_root["g"].parent_key) == ("space", ("g",), "f:0")
    assert len([a for a in result.artifacts if a.parent_key == "g:0"]) == 100
    assert [a.root_id for a in result.artifacts if a.parent_key == "1:0"] == ["a", "b", "c", "d", "f"]
    summary = plan.summarize(result.artifacts, 0)
    assert summary["spaces"] == 4 and summary["tree"][0]["pages"] == sum(len(a.members) for a in result.artifacts)
    assert [(t["title"], t["depth"]) for t in summary["tree"]] == [
        ("Home", 1),
        ("D over", 2),
        ("F over", 2),
        ("G over", 3),
    ]


def test_nesting_stops_at_the_depth_limit_and_a_large_subtree_stays_one_artifact():
    nodes = {"1": plan.Node("1", "page", "Home", None), "x": plan.Node("x", "page", "X", "1")}
    nodes["y"] = plan.Node("y", "page", "Y", "x")
    nodes.update(pages("z", 100, "y"))
    deep = plan_of(nodes, space_max_depth=2)
    roles = {a.root_id: (a.role, len(a.members)) for a in deep.artifacts}
    assert roles["x"] == ("space", 1) and roles["y"] == ("artifact", 101)
    flat = plan_of(nodes, space_max_depth=1)
    assert {a.root_id: a.role for a in flat.artifacts if a.parent_key} == {"x": "artifact"}
    assert len(next(a for a in flat.artifacts if a.root_id == "x").members) == 102
    wide = plan_of(nodes, space_max_depth=5)
    assert {a.root_id: a.role for a in wide.artifacts if a.parent_key == "x:0"} == {"y": "space"}
    assert plan.summarize(wide.artifacts, 0)["spaces"] == 3


def test_folders_add_structure_not_size_and_an_empty_folder_is_omitted():
    nodes = {
        "1": plan.Node("1", "page", "Home", None),
        "f1": plan.Node("f1", "folder", "Hundred", "1", position=0),
        "f2": plan.Node("f2", "folder", "Over", "1", position=1),
        "f3": plan.Node("f3", "folder", "Empty", "1", position=2),
        "f4": plan.Node("f4", "folder", "Only empty inside", "1", position=3),
        "f5": plan.Node("f5", "folder", "Empty inner", "f4"),
        "f6": plan.Node("f6", "folder", "One page", "1", position=4),
        "p6": plan.Node("p6", "page", "Sole page", "f6"),
    }
    nodes.update(pages("a", 100, "f1"))
    nodes.update(pages("b", 101, "f2"))
    result = plan_of(nodes)
    plan.validate(result.artifacts, max_depth=3)
    by_root = {a.root_id: a for a in result.artifacts}
    assert "f3" not in by_root and "f4" not in by_root and "f5" not in by_root and "f6" not in by_root
    assert (by_root["f1"].role, by_root["f1"].synthetic, len(by_root["f1"].members)) == ("artifact", True, 100)
    assert (by_root["f2"].role, by_root["f2"].synthetic, by_root["f2"].members) == ("space", True, ())
    assert by_root["p6"].members == ("p6",) and by_root["p6"].parent_key == "1:0"
    assert len([a for a in result.artifacts if a.parent_key == "f2:0"]) == 101


def test_other_top_level_trees_attach_after_the_home_pages_children():
    nodes = {
        "1": plan.Node("1", "page", "Home", None),
        "2": plan.Node("2", "page", "Under home", "1"),
        "9": plan.Node("9", "page", "Elsewhere", None, position=0),
        "10": plan.Node("10", "page", "Elsewhere child", "9"),
    }
    result = plan_of(nodes)
    assert shape(result) == [
        ("1", "space", ("1",), None, 0),
        ("2", "artifact", ("2",), "1:0", 0),
        ("9", "artifact", ("9", "10"), "1:0", 1),
    ]


def test_a_missing_restricted_or_oversized_home_gives_a_synthetic_root_without_copied_content():
    nodes = {
        "1": plan.Node("1", "page", "Home", None),
        "2": plan.Node("2", "page", "Open", "1"),
        "3": plan.Node("3", "page", "Other", None),
    }
    restricted = {"1": True, "2": False, "3": False}
    closed = plan.build_plan(
        nodes, restricted, home_id="1", cloud_id="c", limits=LIMITS, space_id="77", space_name="Engineering"
    )
    root = closed.artifacts[0]
    assert (root.root_id, root.synthetic, root.members, root.title, root.role) == (
        "space-77",
        True,
        (),
        "Engineering",
        "space",
    )
    assert [a.root_id for a in closed.artifacts[1:]] == ["3"] and "1" not in {
        m for a in closed.artifacts for m in a.members
    }
    assert [s.id for s in closed.skipped] == ["1"]
    absent = plan_of({k: v for k, v in nodes.items() if k != "1"}, home_id=None, space_id="77", space_name="E")
    assert absent.artifacts[0].synthetic and absent.artifacts[0].root_id == "space-77"
    huge = {"1": plan.Node("1", "page", "Home", None, revisions=20000), "2": plan.Node("2", "page", "Open", "1")}
    big = plan_of(huge, space_id="77")
    assert big.artifacts[0].synthetic and [s.reason for s in big.skipped] == ["too_large"]
    assert [a.root_id for a in big.artifacts[1:]] == ["2"]


def test_a_space_over_a_thousand_direct_members_is_refused():
    nodes = {"1": plan.Node("1", "page", "Home", None)}
    nodes.update(pages("m", 1001, "1"))
    refused = plan_of(nodes)
    assert refused.refused == {"code": "too_many_members", "title": "Home", "count": 1001, "limit": 1000}
    nodes.pop("m1000")
    assert plan_of(nodes).refused is None
    with pytest.raises(plan.PlanInvalid) as raised:
        plan.validate(refused.artifacts, max_depth=3)
    assert raised.value.reason == "too_many_members"


def test_a_plan_with_a_cycle_a_page_assigned_twice_or_a_bad_parent_is_invalid():
    def item(root, parent=None, position=0, members=(), role="space"):
        return plan.PlannedArtifact(root, 0, 0, root, tuple(members), "e" + root, role, parent, position)

    root = item("r")
    plan.validate([root, item("a", "r:0", members=("p",), role="artifact")], max_depth=3)
    cases = {
        "cycle": [root, item("a", "b:0"), item("b", "a:0")],
        "page_assigned_twice": [root, item("a", "r:0", 0, ("p",), "artifact"), item("b", "r:0", 1, ("p",), "artifact")],
        "parent_missing": [root, item("a", "nope:0")],
        "position_taken": [root, item("a", "r:0", 0), item("b", "r:0", 0)],
        "not_rooted": [item("a", "b:0"), item("b", "a:0")],
        "too_deep": [root, item("a", "r:0"), item("b", "a:0"), item("c", "b:0"), item("d", "c:0")],
    }
    for reason, artifacts in cases.items():
        with pytest.raises(plan.PlanInvalid) as raised:
            plan.validate(artifacts, max_depth=3)
        assert raised.value.reason == reason


def test_restricted_page_subtree_and_folder_are_skipped_and_unknown_fails_closed():
    nodes = {
        "1": plan.Node("1", "page", "Home", None),
        "2": plan.Node("2", "page", "Open", "1"),
        "3": plan.Node("3", "page", "Secret", "1"),
        "4": plan.Node("4", "page", "Under secret", "3"),
        "5": plan.Node("5", "folder", "Closed folder", "1"),
        "6": plan.Node("6", "page", "In closed folder", "5"),
        "7": plan.Node("7", "page", "Unknown", "1"),
    }
    restricted = {"1": False, "2": False, "3": True, "4": False, "5": True, "6": False, "7": None}
    result = plan.build_plan(nodes, restricted, home_id="1", cloud_id="c", limits=LIMITS)
    assert [a.root_id for a in result.artifacts] == ["1", "2"]
    reasons = {s.id: (s.reason, s.descendants) for s in result.skipped}
    assert reasons == {
        "3": ("restricted", 1),
        "5": ("restricted", 1),
        "7": ("restriction_unknown", 0),
    }
    assert result.strip_macros is True
    missing = plan.build_plan(nodes, {}, home_id="1", cloud_id="c", limits=LIMITS)
    assert missing.artifacts == [] and {s.reason for s in missing.skipped} == {"restriction_unknown"}
    assert len(missing.skipped) == len(nodes)


def test_an_oversized_tree_splits_keeping_its_container_and_order_and_an_unsplittable_page_is_reported():
    nodes = {
        "1": plan.Node("1", "page", "Top", None, revisions=6000),
        "2": plan.Node("2", "page", "A", "1", revisions=6000),
        "3": plan.Node("3", "page", "B", "2", revisions=10),
        "4": plan.Node("4", "page", "C", "1", revisions=20000),
    }
    result = plan.build_plan(nodes, {k: False for k in nodes}, home_id=None, cloud_id="c", limits=LIMITS, space_id="1")
    assert shape(result) == [
        ("space-1", "space", (), None, 0),
        ("1", "artifact", ("1",), "space-1:0", 0),
        ("2", "artifact", ("2", "3"), "space-1:0", 1),
    ]
    assert [(s.id, s.reason) for s in result.skipped] == [("4", "too_large")]
    plan.validate(result.artifacts, max_depth=3)


def test_bundle_references_every_attachment_version_and_passes_real_validation(client, site, tmp_path):
    seed_guide(site)
    built, manifest = build(client, tmp_path)
    assert manifest.artifact.origin == "confluence" and manifest.artifact.status == "draft"
    assert set(manifest.required_capabilities) == {"assets", "asset_names", "page_tree", "original_dates", "origin"}
    assert [r.number for r in manifest.home_revisions()] == [1, 2]
    assert {r.provenance.original_id for r in manifest.home_revisions()} == {
        "confluence:cloud-1:20:v1",
        "confluence:cloud-1:20:v2",
    }
    assert manifest.artifact.original_created_at is not None
    assert all(p.original_created_at is None for p in manifest.pages if p.id == "home")
    assert {p.id: p.parent_id for p in manifest.pages} == {"home": None, "c21": None, "c22": "c21"}
    assert {a.filename for a in manifest.assets} == {"diagram.png", "report.pdf"}
    assert len(manifest.assets) == 3 and all(a.referenced_by for a in manifest.assets)
    with zipfile.ZipFile(built.path) as archive:
        pages = {r.number: archive.read(r.files.html.path).decode() for r in manifest.home_revisions()}
        names = archive.namelist()
    for asset in manifest.assets:
        assert any(f"agnes-asset:{asset.id}" in html for html in pages.values())
    assert "Attachments" in pages[2] and "report.pdf" in pages[2]
    assert all(r.files.source is not None for r in manifest.page_revisions())
    assert set(manifest.revisions[0].keywords or []) >= {"confluence", "confluence-eng", "roadmap", "team"}
    assert any(n.startswith("assets/") for n in names)


def test_comments_anchor_only_when_unique_and_resolution_needs_a_known_revision(client, site, tmp_path):
    seed_guide(site)
    _, manifest = build(client, tmp_path)
    by_id = {c.id: c for c in manifest.comments}
    unique = by_id["cmc1"]
    assert unique.target.selector == {"exact": "unique phrase", "prefix": "", "suffix": ""}
    assert unique.target.revision == 2 and unique.status == "open"
    ambiguous = by_id["cmc2"]
    assert ambiguous.target.selector is None and ambiguous.target.revision is None
    assert ambiguous.body.startswith("> common words")
    early = by_id["cmc3"]
    assert early.status == "dismissed" and early.status_note == "Resolved in Confluence"
    assert early.addressed_in_revision is None
    fixed = by_id["cmc4"]
    assert fixed.status == "addressed" and fixed.addressed_in_revision == 2
    footer = by_id["cmc5"]
    assert footer.target.selector is None and [r.body for r in footer.replies] == ["reply"]
    assert footer.author_name == "Grace Hopper" and footer.replies[0].author_name == "Ada Lovelace"


def test_macro_output_is_replaced_when_anything_was_skipped_and_an_unmatched_macro_fails_closed(client, site, tmp_path):
    seed_guide(site)
    leaking = '<div class="conf-macro output-block" data-macro-name="children"><ul><li>secret child</li></ul></div>'
    site.versions["20"][1]["body"] = "<p>intro</p>" + leaking
    site.versions["20"][1]["storage"] = '<ac:structured-macro ac:name="children"/>'
    _, manifest = build(client, tmp_path, strip=True)
    with zipfile.ZipFile(tmp_path / "bundle.zip") as archive:
        html = archive.read(manifest.home_revisions()[1].files.html.path).decode()
    assert "secret child" not in html and "/p/confluence/cloud-1/21" in html
    site.versions["20"][1]["storage"] = (
        '<ac:structured-macro ac:name="children"/><ac:structured-macro ac:name="include"/>'
    )
    with pytest.raises(bundle.PageUnreadable):
        build(client, tmp_path, strip=True)


def test_a_page_with_only_a_children_macro_lists_its_imported_children(client, site, tmp_path):
    seed_guide(site)
    site.add_page("23", "Left out child", parent="20", body="<p>x</p>")
    site.versions["20"][1]["body"] = "<p>intro</p>"
    site.versions["20"][1]["storage"] = '<ac:structured-macro ac:name="children"/>'
    _, manifest = build(client, tmp_path, members=("20", "21", "22"), strip=True)
    with zipfile.ZipFile(tmp_path / "bundle.zip") as archive:
        html = archive.read(manifest.home_revisions()[1].files.html.path).decode()
    assert 'href="/p/confluence/cloud-1/21">Child</a>' in html
    assert "/p/confluence/cloud-1/22" not in html and "/p/confluence/cloud-1/23" not in html
    assert "Open the page in Confluence" not in html


def test_a_second_children_macro_neither_repeats_the_list_nor_points_back_to_confluence():
    twice = '<ul class="childpages-macro"><li>a</li></ul><p>mid</p><ul class="childpages-macro"><li>b</li></ul>'
    out = convert.convert_body(
        twice,
        site_base="https://acme.atlassian.net",
        index=convert.AttachmentIndex([]),
        shas={},
        when=datetime(2025, 3, 1, tzinfo=UTC),
        strip_macros=True,
        source_url="https://acme.atlassian.net/wiki/x",
        page_id="1",
        cloud_id="cloud-1",
        children=[("21", "Child")],
    )
    assert out.body.count("/p/confluence/cloud-1/21") == 1
    assert "mid" in out.body and "Open the page in Confluence" not in out.body
    from src.knowledge_import import verify_content

    site = verify_content.Site(base="https://acme.atlassian.net", host="acme.atlassian.net", cloud_id="cloud-1")
    features = verify_content.destination_features(f"<main>{out.body}</main>", site)
    assert "mid" in features.text
    assert not features.links and "Child" not in features.text


def test_an_unmatched_macro_in_an_old_version_skips_only_that_version(client, site, tmp_path):
    seed_guide(site)
    site.versions["20"][0]["storage"] = '<ac:structured-macro ac:name="contentbylabel"/>'
    site.versions["20"][1]["body"] += '<ul class="childpages-macro"><li>secret child</li></ul>'
    built, manifest = build(client, tmp_path, strip=True)
    assert len(manifest.home_revisions()) == 1
    assert built.report["revisions_missing"] == 1 and "versions missing" in built.report["partial"]
    with zipfile.ZipFile(tmp_path / "bundle.zip") as archive:
        html = archive.read(manifest.home_revisions()[0].files.html.path).decode()
    assert "unique phrase" in html and "secret child" not in html
    site.versions["20"][0]["storage"] = "<p>old</p>"
    site.versions["20"][1]["storage"] = '<ac:structured-macro ac:name="contentbylabel"/>'
    site.versions["20"][1]["body"] = "<p>no rendering</p>"
    with pytest.raises(bundle.PageUnreadable):
        build(client, tmp_path, strip=True)


def test_a_version_listed_twice_by_confluence_imports_once(client, site, tmp_path):
    seed_guide(site)
    site.versions["20"].insert(0, dict(site.versions["20"][-1]))
    built, manifest = build(client, tmp_path)
    numbers = [r.number for r in manifest.home_revisions()]
    assert numbers == sorted(set(numbers)) and len(numbers) == len(site.versions["20"]) - 1


def test_a_version_list_over_the_response_limit_imports_every_version_and_a_page_still_too_large_fails_the_bundle(
    client, site, tmp_path, monkeypatch
):
    seed_guide(site)
    for version in site.versions["20"]:
        version["storage"] += "<p>" + "a" * 1500 + "</p>"
    (tmp_path / "full").mkdir()
    _, expected = build(client, tmp_path / "full", members=("20",))
    monkeypatch.setattr(confluence_client, "MAX_RESPONSE_BYTES", 3000)
    (tmp_path / "capped").mkdir()
    _, manifest = build(client, tmp_path / "capped", members=("20",))
    assert [r.model_dump() for r in manifest.home_revisions()] == [r.model_dump() for r in expected.home_revisions()]
    with (
        zipfile.ZipFile(tmp_path / "full" / "bundle.zip") as full,
        zipfile.ZipFile(tmp_path / "capped" / "bundle.zip") as capped,
    ):
        for want, got in zip(expected.home_revisions(), manifest.home_revisions(), strict=True):
            assert capped.read(got.files.source.path) == full.read(want.files.source.path)
    site.versions["21"][0]["storage"] = site.versions["21"][0]["body"] = "<p>" + "b" * 4000 + "</p>"
    (tmp_path / "child").mkdir()
    with pytest.raises(ConfluenceError) as failed:
        build(client, tmp_path / "child")
    assert failed.value.code == "response_too_large"


def test_extra_renderings_are_safe_but_jira_must_match_exactly():
    from collections import Counter

    assert not bundle.macros_unmatched(Counter(children=1), Counter(children=3))
    assert bundle.macros_unmatched(Counter(contentbylabel=1), Counter())
    assert not bundle.macros_unmatched(Counter(children=2), Counter())
    assert bundle.macros_unmatched(Counter(children=1, contentbylabel=1), Counter(children=1))
    assert not bundle.macros_unmatched(Counter(jira=1), Counter(jira=1))
    assert bundle.macros_unmatched(Counter(jira=1), Counter(jira=2))
    assert not bundle.macros_unmatched(Counter(), Counter(jira=2))


def test_download_refuses_a_foreign_redirect_and_forwards_no_credentials_across_origins(client, site):
    seed_guide(site)
    chunks: list[bytes] = []
    size = client.download(
        "/rest/api/content/20/child/attachment/1/download", {"version": 1}, chunks.append, max_bytes=1000
    )
    assert size == len(PNG) and b"".join(chunks) == PNG
    first, second = site.downloads
    assert first[1].get("Authorization") == "Bearer AT1" and "Authorization" not in second[1]
    site.downloads.clear()
    site.redirect_to = "https://evil.example.com/steal"
    with pytest.raises(ConfluenceError) as refused:
        client.download(
            "/rest/api/content/20/child/attachment/1/download", {"version": 1}, chunks.append, max_bytes=1000
        )
    assert refused.value.code == "redirect_refused" and len(site.downloads) == 1
    site.redirect_to = "http://api.media.atlassian.com/file/1-1/binary"
    with pytest.raises(ConfluenceError):
        client.download(
            "/rest/api/content/20/child/attachment/1/download", {"version": 1}, chunks.append, max_bytes=1000
        )
    site.redirect_to = None
    with pytest.raises(ConfluenceError) as large:
        client.download("/rest/api/content/20/child/attachment/1/download", {"version": 1}, chunks.append, max_bytes=4)
    assert large.value.code == "file_too_large"


def test_a_restriction_that_cannot_be_read_counts_as_restricted(client, site):
    seed_guide(site)
    site.restricted["20"] = "error"
    site.restricted["21"] = "malformed"
    site.restricted["22"] = True
    assert source.read_restriction(client, "20") is None
    assert source.read_restriction(client, "21") is None
    assert source.read_restriction(client, "22") is True
    assert source.read_restriction(client, "10") is False


def _convert(body, *, strip=False, page_id="1", versions=((1, datetime(2025, 1, 1, tzinfo=UTC)),)):
    index = convert.AttachmentIndex([convert.AttachmentMeta("att10", "diagram.png", tuple(versions))])
    return convert.convert_body(
        body,
        site_base="https://acme.atlassian.net",
        index=index,
        shas={("att10", 1): "a" * 64},
        when=datetime(2025, 3, 1, tzinfo=UTC),
        strip_macros=strip,
        source_url="https://acme.atlassian.net/wiki/x",
        page_id=page_id,
        cloud_id="cloud-1",
    )


def test_page_links_of_the_connected_site_become_stable_agnes_links():
    body = (
        '<a href="/wiki/spaces/ENG/pages/555/Title#sec">a</a>'
        '<a href="https://acme.atlassian.net/wiki/spaces/ENG/pages/556">b</a>'
        '<a href="/wiki/pages/viewpage.action?pageId=557">c</a>'
        '<a href="/wiki/x/AbCd" data-linked-resource-type="page" data-linked-resource-id="558">d</a>'
        '<a href="/wiki/x/Ab!d">e</a>'
        '<a href="https://other.atlassian.net/wiki/spaces/ENG/pages/559">f</a>'
    )
    out = _convert(body)
    assert 'href="/p/confluence/cloud-1/555#sec"' in out.body
    assert 'href="/p/confluence/cloud-1/556"' in out.body
    assert 'href="/p/confluence/cloud-1/557"' in out.body
    assert 'href="/p/confluence/cloud-1/558"' in out.body
    assert 'href="https://acme.atlassian.net/wiki/x/Ab!d"' in out.body
    assert out.left_links == {"https://acme.atlassian.net/wiki/x/Ab!d"}
    assert 'href="https://other.atlassian.net/wiki/spaces/ENG/pages/559"' in out.body


def test_tiny_links_decode_to_the_page_they_point_at_and_keep_the_fragment():
    pairs = {"BgD3yw": "3421962246", "JoBI1": "3561521190", "H4A-1Q": "3577708575", "H4A_1Q": "3577643039"}
    for token, page in pairs.items():
        out = _convert(f'<a href="https://acme.atlassian.net/wiki/x/{token}#sec">t</a>')
        assert f'href="/p/confluence/cloud-1/{page}#sec"' in out.body
        assert out.left_links == set()
    for token in ("Ab!d", "AAAAAAAAAAAA", "AAAAAAAAAAAB", "a+bc"):
        out = _convert(f'<a href="https://acme.atlassian.net/wiki/x/{token}">t</a>')
        assert "/p/confluence/" not in out.body
        assert out.left_links == {f"https://acme.atlassian.net/wiki/x/{token}"}


def test_only_static_macros_survive_when_content_was_left_out():
    body = (
        '<div class="panel" data-macro-name="panel"><p>kept</p></div>'
        '<div data-macro-name="custom-plugin"><p>unknown macro output</p></div>'
        '<div data-macro-name="jira-issues"><p>JIRA-1 secret</p></div>'
    )
    out = _convert(body, strip=True)
    assert "kept" in out.body and "unknown macro output" not in out.body and "JIRA-1" not in out.body
    assert dict(out.stripped) == {"custom-plugin": 1, "jira-issues": 1}
    assert dict(
        convert.storage_macro_counts(
            '<ac:structured-macro ac:name="panel"/><ac:structured-macro ac:name="custom-plugin"/>'
        )
    ) == {"custom-plugin": 1}
    assert "unknown macro output" in _convert(body, strip=False).body


def test_dynamic_macros_rendered_without_a_macro_name_are_stripped_by_their_class():
    body = (
        "<p>kept</p>"
        '<ul class="childpages-macro"><li><a href="/wiki/spaces/ENG/pages/5/Secret">Secret child</a></li></ul>'
        '<ul class="content-by-label"><li><a href="/wiki/spaces/ENG/pages/6/L">Labelled page</a></li></ul>'
        '<div class="search-macro aui"><p>Search hint</p></div>'
        '<div class="labelsAlphaList"><p>alpha label</p></div>'
        '<span class="confluence-jim-macro jira-issue" data-jira-key="ABC-1">'
        '<a href="https://acme.atlassian.net/browse/ABC-1">ABC-1</a> Secret summary</span>'
        '<div class="jira-issues"><table class="aui"><tr><td>Issue table row</td></tr></table></div>'
    )
    out = _convert(body, strip=True)
    assert "kept" in out.body
    for text in ("Secret child", "Labelled page", "Search hint", "alpha label", "Secret summary", "Issue table row"):
        assert text not in out.body
    assert dict(out.stripped) == {"children": 1, "contentbylabel": 1, "livesearch": 1, "listlabels": 1, "jira": 2}
    loose = _convert(
        '<table><tr><td><a class="jira-issue-key" data-jira-key="ABC-2">ABC-2</a></td></tr></table>', strip=True
    )
    assert loose.stripped["jira"] == 0
    kept = _convert(body, strip=False).body
    assert "Secret child" in kept and "Labelled page" in kept and "Search hint" in kept


def test_report_and_listing_macros_are_stripped_and_page_local_macros_are_not_counted():
    body = (
        "<p>kept</p>"
        '<table class="aui content-report-table-macro with-extra-columns"><tr><td>Reported page</td></tr></table>'
        '<table class="aui metadata-summary-macro"><tr><td>Summary row</td></tr></table>'
        '<div class="recently-updated recently-updated-sidebar"><ul><li class="update-item">Recent edit</li></ul></div>'
        '<div class="blog-post macro-blank-experience"><p>Blog teaser</p></div>'
        '<div class="profile-macro"><div class="vcard">Someone Private</div></div>'
        '<div class="roadmap-macro-view"><p>Roadmap bar</p></div>'
        '<button class="aui-button create-from-template-button" data-template-id="1">Create page</button>'
    )
    out = _convert(body, strip=True)
    assert "kept" in out.body
    for text in (
        "Reported page",
        "Summary row",
        "Recent edit",
        "Blog teaser",
        "Someone Private",
        "Roadmap bar",
        "Create page",
    ):
        assert text not in out.body
    assert dict(out.stripped) == {
        "content-report-table": 1,
        "detailssummary": 1,
        "recently-updated": 1,
        "blog-posts": 1,
        "profile": 1,
        "roadmap": 1,
        "create-from-template": 1,
    }
    storage = "".join(
        f'<ac:structured-macro ac:name="{name}" ac:schema-version="1"></ac:structured-macro>'
        for name in ("details", "view-file", "widget", "portfolioforjiraplan", "profile")
    )
    assert dict(convert.storage_macro_counts(storage)) == {"profile": 1}


def test_a_connect_app_macro_is_stripped_by_its_container_and_its_signed_frame_never_survives():
    container = (
        '<p>Ticket <span class="ap-container ap-inline" id="embedded-com.vendor.app__vendor-issue-link1234567890123456789">'
        '<span class="ap-content ap-inline" id="content-embedded-com.vendor.app__vendor-issue-link1234567890123456789">'
        '<script class="ap-iframe-body-script" nonce="n">var opts = {"jwt": "signed-token"};</script>'
        "</span></span> tracked</p>"
    )
    out = _convert(container, strip=True)
    assert "Ticket" in out.body and "tracked" in out.body
    assert "signed-token" not in out.body
    assert dict(out.stripped) == {"vendor-issue-link": 1}
    storage = '<ac:structured-macro ac:name="vendor-issue-link" ac:schema-version="1"></ac:structured-macro>'
    assert dict(convert.storage_macro_counts(storage)) == {"vendor-issue-link": 1}
    numbered = _convert(
        '<span class="ap-container" id="embedded-com.vendor.app__chart21234567890123456789">x</span>', strip=True
    )
    assert dict(numbered.stripped) == {"chart2": 1}
    mixed = _convert(
        '<span class="ap-container" id="embedded-com.vendor.app__-Vendor-Chart1234567890123456789">x</span>', strip=True
    )
    assert dict(mixed.stripped) == {"-vendor-chart": 1}
    plain = _convert('<span class="ap-container" id="ordinary__section">kept text</span>', strip=True)
    assert "kept text" in plain.body and not plain.stripped


def test_attachments_resolve_only_by_this_pages_identity():
    other_page = '<img src="/wiki/download/attachments/99/diagram.png?version=1">'
    foreign_host = '<img src="https://other.atlassian.net/wiki/download/attachments/1/diagram.png?version=1">'
    unknown_id = (
        '<img src="/wiki/download/attachments/1/diagram.png" data-linked-resource-type="attachment" '
        'data-linked-resource-id="777">'
    )
    unknown_version = '<img src="/wiki/download/attachments/1/diagram.png?version=9">'
    own = '<img src="/wiki/download/attachments/1/diagram.png?version=1">'
    for body in (other_page, foreign_host, unknown_id, unknown_version):
        out = _convert(body)
        assert "agnes-asset:" not in out.body and out.refs == {}
    assert f"agnes-asset:{'a' * 64}" in _convert(own).body


def test_a_restriction_answer_that_is_not_complete_counts_as_restricted(client, site):
    seed_guide(site)
    for mode in ("wrongop", "counts", "foreign_next", "nested_next", "bad_size"):
        site.restricted["20"] = mode
        assert source.read_restriction(client, "20") is None, mode


def test_cut_replies_and_a_page_left_out_mark_the_artifact_partial(client, site, tmp_path, monkeypatch):
    seed_guide(site)
    monkeypatch.setattr(source, "MAX_REPLIES", 1)
    for index in range(3):
        site.comments["20"].append(
            {
                "id": f"r{index}",
                "kind": "footer",
                "createdAt": "2024-03-01T00:00:00Z",
                "body": "<p>x</p>",
                "page": "20",
                "parent": "c5",
            }
        )
    site.hook = lambda n, path, query: (404, {}) if path == "/api/v2/pages/22" and "version" in query else None
    built, manifest = build(client, tmp_path)
    assert built.report["counters"]["comments_truncated"] == 3
    assert {"pages left out", "replies cut"} <= set(built.report["partial"])
    assert [e["id"] for e in built.report["excluded"]] == ["22"]
    assert "c22" not in {p.id for p in manifest.pages}


def test_comment_author_and_date_are_the_creation_not_the_last_edit(client, site, tmp_path):
    seed_guide(site)
    site.comments["20"] += [
        {
            "id": "e1",
            "kind": "footer",
            "createdAt": "2024-02-10T00:00:00Z",
            "editedAt": "2024-09-09T00:00:00Z",
            "editor": "u1",
            "author": "u2",
            "body": "<p>edited</p>",
            "page": "20",
        },
        {
            "id": "e2",
            "kind": "footer",
            "createdAt": "2024-02-11T00:00:00Z",
            "editedAt": "2024-09-10T00:00:00Z",
            "editor": "u1",
            "author": "u2",
            "body": "<p>nover</p>",
            "page": "20",
            "no_versions": True,
        },
    ]
    built, manifest = build(client, tmp_path)
    by_id = {c.id: c for c in manifest.comments}
    assert by_id["cme1"].created_at == datetime(2024, 2, 10, tzinfo=UTC) and by_id["cme1"].author_name == "Grace Hopper"
    assert by_id["cme2"].created_at == datetime(2024, 9, 10, tzinfo=UTC) and by_id["cme2"].author_name == "Ada Lovelace"
    assert built.report["counters"]["comment_dates_fallback"] == 1


def test_a_promoted_folder_and_a_synthetic_root_get_a_title_only_home_over_their_pages(client, site, tmp_path):
    site.add_folder("40", "Docs", parent="10")
    site.add_page("41", "First", parent="40", parent_type="folder", body="<p>one</p>")
    site.add_page("42", "Second", parent="40", parent_type="folder", body="<p>two</p>")
    tree = source.read_tree(client, "1")
    folder = plan.PlannedArtifact("40", 0, 1, "Docs", ("41", "42"), plan.export_id("cloud-1", "40", 0), synthetic=True)
    built = bundle.build_bundle(env_for(client), folder, tree.nodes, str(tmp_path / "folder.zip"), str(tmp_path))
    manifest = transfer.validate_archive(built.path, TRANSFER)
    assert manifest.artifact.title == "Docs" and manifest.artifact.origin == "confluence"
    assert {p.id: p.parent_id for p in manifest.pages} == {"home": None, "c41": None, "c42": None}
    assert len({p.position for p in manifest.pages}) == 3
    home = manifest.home_revisions()
    assert [r.number for r in home] == [1] and home[0].provenance.original_id == "confluence:cloud-1:40:v1"
    root = plan.PlannedArtifact(
        plan.synthetic_root_id("1"), 0, 0, "Engineering", (), plan.export_id("cloud-1", "space-1", 0), synthetic=True
    )
    only = bundle.build_bundle(env_for(client), root, tree.nodes, str(tmp_path / "root.zip"), str(tmp_path))
    rooted = transfer.validate_archive(only.path, TRANSFER)
    assert [p.id for p in rooted.pages] == ["home"] and rooted.artifact.title == "Engineering"


def test_the_shipped_files_of_the_spaces_import_name_no_customer():
    root = Path(__file__).resolve().parents[1]
    files = [
        *sorted((root / "src" / "knowledge_import").glob("*.py")),
        root / "src" / "repositories" / "knowledge_imports_pg.py",
        root / "migrations" / "versions" / "0695_knowledge_import_spaces.py",
        root / "changelog.d" / "confluence-import-nested-spaces.md",
    ]
    assert files and all(f.exists() for f in files)
    assert [f.name for f in files if "keboola" in f.read_text().lower()] == []


def test_a_folder_at_the_nesting_limit_stays_one_bundle_and_a_home_only_space_keeps_its_role():
    nodes = {"1": plan.Node("1", "page", "Home", None), "f": plan.Node("f", "folder", "Wide", "1")}
    nodes.update(pages("p", 101, "f"))
    result = plan_of(nodes, space_max_depth=1)
    folder = [a for a in result.artifacts if a.parent_key]
    assert [(a.root_id, a.synthetic, len(a.members)) for a in folder] == [("f", True, 101)]
    alone = plan_of({"1": plan.Node("1", "page", "Home", None)})
    assert [(a.root_id, a.role) for a in alone.artifacts] == [("1", "space")]
    assert alone.refused is None
    plan.validate(alone.artifacts, max_depth=3)


def test_a_clean_synthetic_container_carries_no_metadata_of_its_source_page(client, site, tmp_path):
    site.add_page("10", "Secret title", body="<p>hidden</p>")
    tree = source.read_tree(client, "1")
    planned = plan.PlannedArtifact(
        "10", 0, 0, "Engineering", (), plan.export_id("cloud-1", "10", 0), role="space", synthetic=True, clean=True
    )
    built = bundle.build_bundle(env_for(client), planned, tree.nodes, str(tmp_path / "clean.zip"), str(tmp_path))
    manifest = transfer.validate_archive(built.path, TRANSFER)
    home = manifest.home_revisions()
    assert manifest.artifact.title == "Engineering" and manifest.artifact.original_created_at is None
    assert [r.provenance.original_id for r in home] == ["confluence:cloud-1:fallback-10:v1"]
    assert home[0].author_name is None and "Secret" not in home[0].title
    with zipfile.ZipFile(built.path) as archive:
        text = "".join(archive.read(n).decode(errors="ignore") for n in archive.namelist())
    assert "Secret title" not in text and "pages/10" not in text


def document_nodes():
    return {
        "1": plan.Node("1", "page", "Home", None),
        "2": plan.Node("2", "page", "Child", "1", position=0),
        "3": plan.Node("3", "page", "Other", "1", position=1),
    }


def test_a_home_with_content_becomes_the_first_document_of_a_grouping_only_space():
    result = plan_of(document_nodes(), document_roots={"1"})
    assert [(a.key, a.role, a.members, a.parent_key, a.position, a.synthetic) for a in result.artifacts] == [
        ("1:0", "space", (), None, 0, True),
        ("1:1", "artifact", ("1",), "1:0", 0, False),
        ("2:0", "artifact", ("2",), "1:0", 1, False),
        ("3:0", "artifact", ("3",), "1:0", 2, False),
    ]
    assert len({a.export_id for a in result.artifacts}) == 4
    plan.validate(result.artifacts, max_depth=3)
    assert plan.artifact_from_dict(plan.artifact_dict(result.artifacts[1])).part == 1


def test_a_nested_hub_with_content_gets_its_document_first_and_without_roots_nothing_changes():
    nodes = {"1": plan.Node("1", "page", "Home", None), "2": plan.Node("2", "page", "Hub", "1", position=0)}
    nodes.update(pages("a", 3, "2"))
    nodes.update(pages("b", 2, "1"))
    options = {"artifact_max_pages": 2}
    plain = plan_of(nodes, **options)
    documented = plan_of(nodes, document_roots={"2"}, **options)
    hub = next(a for a in documented.artifacts if a.key == "2:0")
    assert hub.role == "space" and hub.synthetic and hub.members == ()
    first = min((a for a in documented.artifacts if a.parent_key == "2:0"), key=lambda a: a.position)
    assert (first.key, first.members, first.position) == ("2:1", ("2",), 0)
    members = [m for a in documented.artifacts for m in a.members]
    assert sorted(members) == sorted(set(members)) and "2" in members
    plan.validate(documented.artifacts, max_depth=3)
    assert plan_of(nodes, document_roots=(), **options).artifacts == plain.artifacts
    plain_hub = next(a for a in plain.artifacts if a.key == "2:0")
    assert plain_hub.members == ("2",) and not plain_hub.synthetic


def test_has_text_ignores_navigation_macros_and_markup_but_not_real_text():
    search = (
        '<ac:structured-macro ac:name="livesearch" ac:schema-version="1" ac:macro-id="x">'
        '<ac:parameter ac:name="spaceKey">ENG</ac:parameter></ac:structured-macro><p>&nbsp;</p>'
        '<ac:structured-macro ac:name="children"/><ac:macro ac:name="toc"></ac:macro>'
    )
    assert convert.has_text(search) is False
    assert convert.has_text("") is False
    assert convert.has_text(search + "<p>Read the rules first</p>") is True
    assert (
        convert.has_text(
            '<ac:structured-macro ac:name="info"><ac:rich-text-body><p>Note</p></ac:rich-text-body></ac:structured-macro>'
        )
        is True
    )


def test_has_text_counts_any_structured_content_as_content():
    code = '<ac:structured-macro ac:name="code"><ac:plain-text-body><![CDATA[select 1]]></ac:plain-text-body></ac:structured-macro>'
    link = '<ac:link><ri:page ri:content-title="Other"/></ac:link>'
    image = '<ac:image><ri:attachment ri:filename="a.png"/></ac:image>'
    assert convert.has_text(code) is True
    assert convert.has_text(link) is True
    assert convert.has_text(image) is True
    assert convert.has_text('<p><img src="x.png"/></p>') is True
    assert convert.has_text('<ac:structured-macro ac:name="livesearch"/><p> </p>') is False


def hub_row(**changes):
    row = {"role": "space", "synthetic": True, "fallback": False, "part": 0, "root_page_id": "9"}
    return {**row, **changes}


def test_a_document_hub_is_rechecked_with_its_root_page_and_its_fallback_is_not():
    hubs = frozenset({"9"})
    document = hub_row(part=1, synthetic=False, role="artifact")
    assert run.is_document_hub(hub_row(), hubs)
    assert run.recheck_members(hub_row(), [], hubs) == ["9"]
    assert not run.is_document_hub(hub_row(fallback=True), hubs)
    assert run.recheck_members(hub_row(fallback=True), [], hubs) == []
    assert not run.is_document_hub(hub_row(root_page_id="8"), hubs)
    assert not run.is_document_hub(document, hubs)
    assert run.recheck_members(document, ["9"], hubs) == ["9"]


def test_an_empty_root_that_gained_content_makes_the_plan_stale():
    class N:
        version = 3

    seen = []

    def has_content(page_id, number):
        seen.append((page_id, number))
        return page_id == "2"

    assert run.empty_roots_gained_content(["1"], {"1": N()}, has_content) is False
    assert run.empty_roots_gained_content(["1", "2"], {"1": N(), "2": N()}, has_content) is True
    assert run.empty_roots_gained_content(["3"], {}, has_content) is True
    assert seen[0] == ("1", 3)
    stored = {"source_digest": "d", "artifacts": [], "skipped": [], "strip_macros": False}
    assert run.plan_digest({**stored, "empty_roots": ["1"]}) != run.plan_digest(stored)


def test_the_latest_rate_limit_moment_is_kept_and_a_stop_wins():
    short = ConfluenceError("rate_limited", 429, retry_after=60.0)
    long = ConfluenceError("rate_limited", 429, retry_after=600.0)
    later = run._Defer(datetime(2030, 1, 1, tzinfo=UTC))
    assert run.first_failure([short, long, later]) is long
    assert run.first_failure([long, short]) is long
    stop = run._Stop("cancel")
    assert run.first_failure([short, stop, long]) is stop
    outage = ConfluenceError("upstream_error", 502)
    assert run.first_failure([outage, long]) is long
    assert run.first_failure([outage, later]) is outage
    fatal = ConfluenceError("forbidden", 403)
    assert run.first_failure([long, fatal, outage]) is fatal


def test_stored_timings_keep_full_precision_across_many_short_slices():
    stored: dict = {}
    for _ in range(100):
        stored = run.merged_timings(stored, {"build_seconds": 0.04, "download_bytes": 3})
    assert stored["build_seconds"] == pytest.approx(4.0)
    assert stored["download_bytes"] == 300 and isinstance(stored["download_bytes"], int)


def test_client_waits_count_the_time_slept_and_leave_it_out_of_the_download(site, monkeypatch):
    seed_guide(site)
    now = [0.0]

    def oversleep(seconds):
        now[0] += seconds * 5

    plain = site.stream_factory()
    failed: list[bool] = []

    @contextlib.contextmanager
    def flaky(url, headers, client=None):
        if not failed:
            failed.append(True)
            yield 503, {}, iter(())
            return
        with plain(url, headers) as answer:
            yield answer

    monkeypatch.setattr(confluence_client, "_stream", flaky)
    site.hook = lambda count, path, query: (503,) if count == 1 else None
    slow = ConfluenceClient(
        base=api_base(auth_kind="oauth", cloud_id="cloud-1", site_url=None),
        authorization=lambda: "Bearer AT1",
        sleep=oversleep,
        clock=lambda: now[0],
    )
    source.read_space(slow, "1")
    slow.download(
        "/rest/api/content/20/child/attachment/1/download", {"version": 1}, lambda chunk: None, max_bytes=1000
    )
    spent = slow.timings()
    assert spent["wait_seconds"] == 10.0
    assert spent["request_seconds"] == 0.0 and spent["download_seconds"] == 0.0
    assert spent["download_bytes"] == len(PNG)


def test_a_page_tree_search_box_counts_as_its_macro_so_the_page_imports():
    from src.knowledge_import import convert
    from src.knowledge_import.bundle import macros_unmatched

    storage = (
        '<ac:structured-macro ac:name="pagetreesearch" ac:schema-version="1" />'
        '<p><ac:structured-macro ac:name="pagetree" ac:schema-version="1"></ac:structured-macro></p>'
    )
    rendered = (
        '<div id="pagetreesearch"><form method="POST" action="/wiki/plugins/pagetreesearch/pagetreesearch.action"'
        ' class="aui" name="pagetreesearchform"><label>Find a page</label><input type="text" name="queryString"/>'
        '<input type="submit" class="aui-button" value="Search"/></form></div>'
        '<p><div class="plugin_pagetree"><ul><li>Meeting notes</li></ul></div></p>'
        "<p>After the tree</p>"
    )
    out = _convert(rendered, strip=True)
    assert "Find a page" not in out.body and "Meeting notes" not in out.body and "After the tree" in out.body
    assert not macros_unmatched(convert.storage_macro_counts(storage), out.stripped)
    from src.knowledge_import import verify_content

    site = verify_content.Site(base="https://acme.atlassian.net", host="acme.atlassian.net", cloud_id="cloud-1")
    imported = verify_content.destination_features(f"<main>{out.body}</main>", site)
    original = verify_content.source_features(rendered, site, frozenset(out.stripped))
    assert original.text == imported.text
    namespaced = (
        '<div data-macro-name="pagetree">Removed</div><x:section class="plugin_pagetree"><p>Keep 42</p></x:section>'
    )
    kept = _convert(namespaced, strip=True)
    assert "Keep 42" in kept.body
    assert verify_content.source_features(namespaced, site, frozenset(kept.stripped)).text == (
        verify_content.destination_features(f"<main>{kept.body}</main>", site).text
    )
    assert (
        convert.rendered_macro_name(
            "form", {"class": "aui search-macro", "action": "/wiki" + convert.PAGE_TREE_SEARCH_ACTION}
        )
        == "livesearch"
    )
    authored = _convert('<div id="pagetreesearch"><p>Important instructions</p></div>', strip=True)
    assert "Important instructions" in authored.body and not authored.stripped
