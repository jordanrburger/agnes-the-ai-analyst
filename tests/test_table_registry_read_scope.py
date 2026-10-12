from src.table_registry_read_scope import table_registry_read_scope, within_read_scope


class _CountingRepo:
    def __init__(self):
        self.calls = 0
        self.rows = [{"id": "t1", "name": "one"}]

    def list_all(self):
        self.calls += 1
        return [dict(r) for r in self.rows]

    def get(self, table_id):
        self.calls += 1
        return next((dict(r) for r in self.rows if r["id"] == table_id), None)

    def register(self, row):
        self.calls += 1
        self.rows.append(row)


def test_reads_inside_a_scope_hit_the_repository_once_and_hand_out_copies():
    repo = _CountingRepo()
    with table_registry_read_scope():
        scoped = within_read_scope(repo)
        first = scoped.list_all()
        first[0]["name"] = "mutated"
        assert scoped.list_all() == [{"id": "t1", "name": "one"}]
        assert scoped.get("t1") == {"id": "t1", "name": "one"}
        scoped.get("t1")
    assert repo.calls == 2


def test_a_write_inside_the_scope_invalidates_and_outside_a_scope_nothing_is_memoized():
    repo = _CountingRepo()
    with table_registry_read_scope():
        scoped = within_read_scope(repo)
        scoped.list_all()
        scoped.register({"id": "t2", "name": "two"})
        assert [r["id"] for r in scoped.list_all()] == ["t1", "t2"]
    assert within_read_scope(repo) is repo
    assert repo.calls == 3
