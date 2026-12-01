from __future__ import annotations

import os
import signal

import sqlalchemy as sa


def test_a_forked_child_queries_on_its_own_connection_and_leaves_the_parents_open(pg_engine_at_head, monkeypatch):
    url = pg_engine_at_head.url.render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("AGNES_DB_URL", url)
    from src import db_pg

    db_pg.dispose()
    parent = db_pg.get_engine()
    backend = sa.text("SELECT pg_backend_pid()")
    with parent.connect() as conn:
        parent_backend = conn.execute(backend).scalar()

    pid = os.fork()
    if pid == 0:
        signal.alarm(20)
        try:
            with db_pg.get_engine().connect() as conn:
                os._exit(0 if conn.execute(backend).scalar() != parent_backend else 1)
        except BaseException:
            os._exit(2)
    _, status = os.waitpid(pid, 0)

    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
    assert db_pg.get_engine() is parent
    with parent.connect() as conn:
        assert conn.execute(backend).scalar() == parent_backend
    db_pg.dispose()
