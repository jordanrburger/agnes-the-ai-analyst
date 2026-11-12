from app.api.table_docs import normalize_gotchas, normalize_platforms


def test_gotchas_keep_only_objects_with_a_body():
    raw = [{"key": True, "body": "ids repeat"}, {"key": True}, "text", {"body": "late"}]
    assert normalize_gotchas(raw) == [
        {"key": True, "body": "ids repeat"},
        {"key": False, "body": "late"},
    ]


def test_gotchas_that_are_not_a_list_read_as_none():
    assert normalize_gotchas("ids repeat") == []
    assert normalize_gotchas(None) == []


def test_platforms_are_strings_and_a_bare_string_is_not_split():
    assert normalize_platforms(["web", 7, None, ""]) == ["web", "7"]
    assert normalize_platforms("web") == []
