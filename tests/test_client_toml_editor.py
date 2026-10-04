import tomllib

import pytest

from cli.clients import _toml as T

BASE = '# top comment\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "/bin/echo"  # keep me\n\n[marketplaces.keep]\nsource_type = "local"\nsource = "/nowhere"\n'


def test_replace_table_appends_when_absent_and_keeps_rest_byte_identical(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE)
    T.replace_table(p, "mcp_servers.agnes", 'command = "/a/agnes"\nargs = ["mcp"]\nstartup_timeout_sec = 30\n')
    new = p.read_text()
    assert new.startswith(BASE)
    assert tomllib.loads(new)["mcp_servers"]["agnes"] == {
        "command": "/a/agnes",
        "args": ["mcp"],
        "startup_timeout_sec": 30,
    }
    assert "# keep me" in new and "# top comment" in new


def test_replace_table_replaces_only_that_table(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE + '\n[mcp_servers.agnes]\ncommand = "/old"\nextra = 1\n\n[after]\nk = 1\n')
    T.replace_table(p, "mcp_servers.agnes", 'command = "/new"\nargs = ["mcp"]\n')
    d = tomllib.loads(p.read_text())
    assert d["mcp_servers"]["agnes"] == {"command": "/new", "args": ["mcp"]}
    assert d["after"] == {"k": 1} and d["mcp_servers"]["other"]["command"] == "/bin/echo"


def test_replace_table_leaves_text_outside_the_table_byte_identical(tmp_path):
    p = tmp_path / "config.toml"
    before = BASE + "\n"
    after = "# about after\n[after]\nk = 1\n"
    p.write_text(before + '[mcp_servers.agnes]\ncommand = "/old"\n\n' + after)
    T.replace_table(p, "mcp_servers.agnes", 'command = "/new"\n')
    new = p.read_text()
    assert new.startswith(before) and new.endswith(after)


def test_array_header_terminates_the_previous_table(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[mcp_servers.agnes]\ncommand = "/old"\n\n[[hooks]]\nname = "h"\n')
    T.replace_table(p, "mcp_servers.agnes", 'command = "/new"\n')
    d = tomllib.loads(p.read_text())
    assert d["mcp_servers"]["agnes"] == {"command": "/new"}
    assert d["hooks"] == [{"name": "h"}]


def test_unparsable_file_is_never_rewritten(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[broken\n")
    with pytest.raises(T.TomlEditError):
        T.replace_table(p, "mcp_servers.agnes", 'command = "/a"\n')
    assert p.read_text() == "[broken\n"


def test_invalid_body_is_never_written(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE)
    with pytest.raises(T.TomlEditError):
        T.replace_table(p, "mcp_servers.agnes", "command = \n")
    assert p.read_text() == BASE
    assert [f.name for f in tmp_path.iterdir()] == ["config.toml"]


def test_replace_table_creates_a_missing_file(tmp_path):
    p = tmp_path / "sub" / "config.toml"
    T.replace_table(p, "mcp_servers.agnes", 'command = "/a"\n')
    assert tomllib.loads(p.read_text()) == {"mcp_servers": {"agnes": {"command": "/a"}}}


def test_append_list_values_dedupes_and_keeps_other_tables(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[sandbox_workspace_write]\nwritable_roots = ["~/x"]\nnetwork_access = true\n\n[other]\na = 1\n')
    T.append_list_values(p, "sandbox_workspace_write", "writable_roots", ["~/.config/agnes", "~/x", "~/.agnes"])
    d = tomllib.loads(p.read_text())
    assert d["sandbox_workspace_write"] == {
        "writable_roots": ["~/x", "~/.config/agnes", "~/.agnes"],
        "network_access": True,
    }
    assert d["other"] == {"a": 1}


def test_merge_inline_map_adds_host(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[features.network_proxy]\nenabled = true\ndomains = { "a.example" = "allow" }\n')
    T.merge_inline_map(p, "features.network_proxy", "domains", {"b.example": "allow"})
    assert tomllib.loads(p.read_text())["features"]["network_proxy"]["domains"] == {
        "a.example": "allow",
        "b.example": "allow",
    }


def test_rerender_keeps_a_subtable_out_of_the_parent(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[mcp_servers.agnes]\nargs = ["a"]\n\n[mcp_servers.agnes.env]\nK = "v"\n')
    T.append_list_values(p, "mcp_servers.agnes", "args", ["b"])
    assert tomllib.loads(p.read_text())["mcp_servers"]["agnes"] == {"args": ["a", "b"], "env": {"K": "v"}}


def test_remove_table(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE + '\n[mcp_servers.agnes]\ncommand = "/a"\n')
    assert T.remove_table(p, "mcp_servers.agnes") is True
    assert p.read_text() == BASE.rstrip("\n") + "\n" or "mcp_servers.agnes" not in p.read_text()
    assert T.remove_table(p, "mcp_servers.agnes") is False


def test_remove_table_takes_its_subtables_with_it(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(
        BASE
        + '\n[mcp_servers.agnes]\ncommand = "/a"\n\n[mcp_servers.agnes.env]\nLOG = "1"\n'
        + '\n[mcp_servers.third]\ncommand = "/o"\n\n[mcp_servers.agnes.tools.query]\nenabled = true\n'
        + '\n[mcp_servers.agnes_server]\nurl = "https://a.example"\n'
    )
    assert T.remove_table(p, "mcp_servers.agnes") is True
    data = tomllib.loads(p.read_text())
    assert set(data["mcp_servers"]) == {"other", "third", "agnes_server"}
    assert data["mcp_servers"]["third"] == {"command": "/o"}
    assert data["marketplaces"]["keep"]["source"] == "/nowhere"
    assert T.remove_table(p, "mcp_servers.agnes") is False


def test_remove_table_finds_a_table_that_exists_only_through_a_subtable(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE + '\n[mcp_servers.agnes.env]\nLOG = "1"\n')
    assert T.remove_table(p, "mcp_servers.agnes") is True
    assert "agnes" not in tomllib.loads(p.read_text()).get("mcp_servers", {})


def test_table_and_read_toml(tmp_path):
    p = tmp_path / "config.toml"
    assert T.read_toml(p) == {}
    assert T.table(p, "mcp_servers.agnes") is None
    p.write_text(BASE)
    assert T.table(p, "marketplaces.keep") == {"source_type": "local", "source": "/nowhere"}
    assert T.table(p, "mcp_servers.agnes") is None


def test_render_table_is_deterministic():
    out = T.render_table(
        "t.x",
        {"s": 'a"b', "b": True, "n": 3, "l": ["x", "y"], "m": {"k": "v"}, "e": []},
    )
    assert out == '[t.x]\ns = "a\\"b"\nb = true\nn = 3\nl = ["x", "y"]\nm = { "k" = "v" }\ne = []\n'
    with pytest.raises(TypeError):
        T.render_table("t", {"f": 1.5})


def test_crlf_lines_outside_our_table_are_kept(tmp_path):
    p = tmp_path / "config.toml"
    p.write_bytes(b"[a]\r\nx = 1\r\n")
    T.replace_table(p, "mcp_servers.agnes", 'command = "/a"\n')
    raw = p.read_bytes()
    assert raw.startswith(b"[a]\r\nx = 1\r\n")
    assert tomllib.loads(raw.decode())["mcp_servers"]["agnes"] == {"command": "/a"}


def test_set_top_level_value_lands_above_the_first_table_and_replaces_in_place(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(BASE)
    T.set_top_level_value(p, "project_doc_max_bytes", 65536)
    first = p.read_text()
    assert tomllib.loads(first)["project_doc_max_bytes"] == 65536
    assert first.index("project_doc_max_bytes") < first.index("[mcp_servers.other]")
    assert first.endswith(BASE[BASE.index("[mcp_servers.other]") :])
    T.set_top_level_value(p, "project_doc_max_bytes", 98304)
    second = p.read_text()
    assert second.count("project_doc_max_bytes") == 1
    assert tomllib.loads(second) == {**tomllib.loads(BASE), "project_doc_max_bytes": 98304}


def test_set_top_level_value_creates_the_file(tmp_path):
    p = tmp_path / "config.toml"
    T.set_top_level_value(p, "project_doc_max_bytes", 65536)
    assert p.read_text() == "project_doc_max_bytes = 65536\n"


def test_remove_top_level_key_restores_the_file_it_was_added_to(tmp_path):
    p = tmp_path / "config.toml"
    for original in (BASE, "", '[only.table]\nk = "v"\n', 'model = "x"\n'):
        p.write_text(original)
        T.set_top_level_value(p, "project_doc_max_bytes", 65536)
        assert T.remove_top_level_key(p, "project_doc_max_bytes") is True
        assert p.read_text() == original
    assert T.remove_top_level_key(p, "project_doc_max_bytes") is False


def test_a_key_of_the_same_name_inside_a_table_is_not_the_top_level_one(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[profiles.x]\nproject_doc_max_bytes = 1\n")
    assert T.remove_top_level_key(p, "project_doc_max_bytes") is False
    T.set_top_level_value(p, "project_doc_max_bytes", 65536)
    data = tomllib.loads(p.read_text())
    assert data["project_doc_max_bytes"] == 65536 and data["profiles"]["x"]["project_doc_max_bytes"] == 1
