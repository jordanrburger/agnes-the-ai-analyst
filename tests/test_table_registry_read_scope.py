from src.table_registry_read_scope import table_registry_read_scope, within_read_scope


class _CountingRepo:
    def __init__(self):
        self.calls = 0
        self.rows = [{"id": "t1", "name": "one"}, {"id": "t2", "name": "two"}]

    def list_all(self):
        self.calls += 1
        return [dict(r) for r in self.rows]

    def get(self, table_id):
        self.calls += 1
        return next((dict(r) for r in self.rows if r["id"] == table_id), None)

    def get_by_name(self, name):
        self.calls += 1
        return next((dict(r) for r in self.rows if r["name"] == name), None)

    def list_name_index(self):
        self.calls += 1
        return [(r["id"], r["name"]) for r in self.rows]

    def register(self, row):
        self.calls += 1
        self.rows.append(row)


def test_one_registry_read_serves_every_lookup_and_hands_out_copies():
    repo = _CountingRepo()
    with table_registry_read_scope():
        scoped = within_read_scope(repo)
        first = scoped.list_all()
        first[0]["name"] = "mutated"
        assert scoped.list_all() == [{"id": "t1", "name": "one"}, {"id": "t2", "name": "two"}]
        assert scoped.get("t1") == {"id": "t1", "name": "one"}
        assert scoped.get("missing") is None
        assert scoped.get_by_name("two") == {"id": "t2", "name": "two"}
        assert scoped.list_name_index() == [("t1", "one"), ("t2", "two")]
    assert repo.calls == 1


def test_a_write_inside_the_scope_invalidates_and_outside_a_scope_nothing_is_memoized():
    repo = _CountingRepo()
    with table_registry_read_scope():
        scoped = within_read_scope(repo)
        scoped.list_all()
        scoped.register({"id": "t3", "name": "three"})
        assert [r["id"] for r in scoped.list_all()] == ["t1", "t2", "t3"]
        assert scoped.get("t3") == {"id": "t3", "name": "three"}
    assert within_read_scope(repo) is repo
    assert repo.calls == 3
