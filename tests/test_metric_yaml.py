from src.metric_yaml import MetricDocument, discover_metric_files, parse_documents


def _doc(label, directory, text):
    return MetricDocument(label=label, directory=directory, text=text)


def test_category_comes_from_the_file_when_present():
    parsed = parse_documents([_doc("a.yml", "other", "name: mrr\ncategory: revenue\nsql: SELECT 1\n")])
    assert [r["id"] for r in parsed.rows] == ["revenue/mrr"]
    assert parsed.rows[0]["category"] == "revenue"


def test_category_falls_back_to_the_directory_name():
    parsed = parse_documents([_doc("revenue/mrr.yml", "revenue", "name: mrr\nsql: SELECT 1\n")])
    assert [r["id"] for r in parsed.rows] == ["revenue/mrr"]
    assert parsed.unreadable == []


def test_a_metric_with_no_category_anywhere_is_unreadable_not_stored_under_a_blank_id():
    parsed = parse_documents([_doc("mrr.yml", "", "name: mrr\nsql: SELECT 1\n")])
    assert parsed.rows == []
    assert parsed.unreadable == ["mrr.yml"]


def test_broken_and_empty_documents_are_unreadable():
    parsed = parse_documents(
        [
            _doc("a/broken.yml", "a", "name: [unclosed\n"),
            _doc("a/empty.yml", "a", ""),
            _doc("a/scalar.yml", "a", "just a string\n"),
        ]
    )
    assert parsed.rows == []
    assert parsed.unreadable == ["a/broken.yml", "a/empty.yml", "a/scalar.yml"]


def test_list_wrapped_table_alias_and_sql_variants_are_normalised():
    text = "- name: m\n  table: orders\n  sql: SELECT 1\n  sql_by_channel: SELECT 2\n"
    row = parse_documents([_doc("c/m.yml", "c", text)]).rows[0]
    assert row["table_name"] == "orders"
    assert row["sql_variants"] == {"by_channel": "SELECT 2"}


def test_discovery_reports_files_the_one_level_glob_skips(tmp_path):
    (tmp_path / "revenue").mkdir()
    (tmp_path / "revenue" / "mrr.yml").write_text("name: mrr\n")
    (tmp_path / "revenue" / "arr.yaml").write_text("name: arr\n")
    (tmp_path / "metrics.yml").write_text("name: top\n")
    (tmp_path / "revenue" / "nested").mkdir()
    (tmp_path / "revenue" / "nested" / "deep.yml").write_text("name: deep\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hidden.yml").write_text("name: hidden\n")
    (tmp_path / "revenue" / "notes.txt").write_text("not yaml")

    found, skipped = discover_metric_files(tmp_path)

    assert [p.name for p in found] == ["arr.yaml", "mrr.yml"]
    assert sorted(p.relative_to(tmp_path).as_posix() for p in skipped) == [
        "metrics.yml",
        "revenue/nested/deep.yml",
    ]


def test_a_single_file_is_discovered_as_itself(tmp_path):
    f = tmp_path / "revenue" / "mrr.yml"
    f.parent.mkdir()
    f.write_text("name: mrr\n")
    found, skipped = discover_metric_files(f)
    assert found == [f]
    assert skipped == []


def test_a_list_with_an_unnamed_entry_keeps_the_named_rows_but_is_unreadable():
    text = "- name: mrr\n  sql: SELECT 1\n- sql: SELECT 2\n- just a string\n"
    parsed = parse_documents([_doc("revenue/all.yml", "revenue", text)])
    assert [r["id"] for r in parsed.rows] == ["revenue/mrr"]
    assert parsed.unreadable == ["revenue/all.yml"]


def test_a_traversal_segment_in_an_upload_name_is_not_a_location():
    from src.metric_yaml import is_directory_import_location, split_upload_name

    assert split_upload_name("../mrr.yml") == ()
    assert split_upload_name("revenue/../mrr.yml") == ()
    assert is_directory_import_location(split_upload_name("../mrr.yml")) is False
    assert split_upload_name("revenue/mrr.yml") == ("revenue", "mrr.yml")
