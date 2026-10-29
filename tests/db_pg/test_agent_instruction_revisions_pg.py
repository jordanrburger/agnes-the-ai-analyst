from __future__ import annotations

import sqlalchemy as sa


def _revisions(engine, agent_id: str) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                sa.text(
                    "SELECT text, source, previous_revision_id IS NULL FROM agent_instruction_revisions "
                    "WHERE agent_id = :id ORDER BY created_at, id"
                ),
                {"id": agent_id},
            )
        ]


def test_an_agent_without_history_records_its_old_text_as_an_import_before_the_first_change(pg_engine_at_head):
    from src.agent_instruction_history import RevisionMeta
    from src.repositories.agents_pg import AgentsPgRepository

    repo = AgentsPgRepository(pg_engine_at_head)
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug, system_prompt) "
                "VALUES ('a1', 'owner', 'A', 'a', 'Old text.')"
            )
        )
    repo.update("a1", name="Renamed")
    assert _revisions(pg_engine_at_head, "a1") == []
    repo.update("a1", system_prompt="Old text.", revision=RevisionMeta(by="owner"))
    assert _revisions(pg_engine_at_head, "a1") == [("Old text.", "import", True)]
    repo.update("a1", system_prompt="New text.", revision=RevisionMeta(by="owner"))
    repo.update("a1", system_prompt="New text.", revision=RevisionMeta(by="owner"))
    assert _revisions(pg_engine_at_head, "a1") == [("Old text.", "import", True), ("New text.", "manual", False)]


def test_refreshing_personal_agent_prompts_records_a_revision_for_each_agent_it_changes(pg_engine_at_head):
    from src.repositories.agents_pg import AgentsPgRepository
    from src.repositories.personal_agents_pg import PersonalAgentsPgRepository

    agents = AgentsPgRepository(pg_engine_at_head)
    agents.create(id="p1", owner_user_id="u1", name="P", slug="p", system_prompt="v1")
    agents.create(id="p2", owner_user_id="u2", name="P", slug="p", system_prompt="Custom.")
    with pg_engine_at_head.begin() as conn:
        for user_id, agent_id in (("u1", "p1"), ("u2", "p2")):
            conn.execute(sa.text("INSERT INTO users (id, email) VALUES (:u, :e)"), {"u": user_id, "e": f"{user_id}@t"})
            conn.execute(
                sa.text("INSERT INTO personal_agents (user_id, agent_id) VALUES (:u, :a)"),
                {"u": user_id, "a": agent_id},
            )
    assert PersonalAgentsPgRepository(pg_engine_at_head).refresh_agent_prompts("v2", ("v1",)) == 1
    assert _revisions(pg_engine_at_head, "p1") == [("v1", "manual", True), ("v2", "import", False)]
    assert _revisions(pg_engine_at_head, "p2") == [("Custom.", "manual", True)]
