from __future__ import annotations

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.session_taxonomy import SessionTaxonomyNode
from src.models.session_topics import SessionTopic, SessionTopicAssignment, SessionTopicRun

MISC_TOPIC_ID = -1


def place(engine: Engine, placements: dict[tuple[str, str], str | None], *, theme: str = "Analytics") -> dict:
    now = datetime.now(UTC)
    run_id = str(uuid.uuid4())
    theme_id = str(uuid.uuid4())
    names = sorted({name for name in placements.values() if name is not None})
    categories = {name: str(uuid.uuid4()) for name in names}
    topics = {name: str(uuid.uuid4()) for name in names}
    topic_ids = {name: index for index, name in enumerate(names)}
    stamps = {"created_at": now, "updated_at": now}
    nodes = [{"id": theme_id, "level": "theme", "parent_id": None, "name": theme, **stamps}]
    for name in names:
        nodes.append({"id": categories[name], "level": "category", "parent_id": theme_id, "name": name, **stamps})
        nodes.append(
            {"id": topics[name], "level": "topic", "parent_id": categories[name], "name": f"{name} topic", **stamps}
        )
    clusters = [{"run_id": run_id, "topic_id": topic_ids[name], "node_id": topics[name]} for name in names]
    clusters.append({"run_id": run_id, "topic_id": MISC_TOPIC_ID, "node_id": None, "is_misc": True})
    with engine.begin() as conn:
        conn.execute(
            sa.update(SessionTopicRun).where(SessionTopicRun.status == "active").values(status="superseded")
        )
        conn.execute(
            sa.insert(SessionTopicRun).values(id=run_id, created_at=now, completed_at=now, status="active")
        )
        conn.execute(sa.insert(SessionTaxonomyNode), nodes)
        conn.execute(
            sa.insert(SessionTopic),
            [{"size": 1, "centroid": [0.0], "is_misc": False, **cluster} for cluster in clusters],
        )
        conn.execute(
            sa.insert(SessionTopicAssignment),
            [
                {
                    "run_id": run_id,
                    "source": source,
                    "thread_id": thread_id,
                    "topic_id": MISC_TOPIC_ID if name is None else topic_ids[name],
                    "assigned_at": now,
                }
                for (source, thread_id), name in placements.items()
            ],
        )
    return {"theme": theme_id, "categories": categories, "topics": topics}
