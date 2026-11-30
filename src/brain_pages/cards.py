from __future__ import annotations

from src.brain_pages.load import People, org_reader, their_words

REVIEW_URL = "/knowledge/memory?sel="
TRASHED = "trashed"


def _reads_transcripts(user: dict) -> bool:
    from app.auth.super_admin import can_read_transcripts
    from src.corporate_memory.curation import curated_domain_ids

    return curated_domain_ids(user) is None and can_read_transcripts(str(user["id"]))


def _curates(user: dict, item_id: str) -> bool:
    from src.corporate_memory.curation import curated_domain_ids
    from src.repositories import memory_items_repo

    curated = curated_domain_ids(user)
    if curated is None:
        return True
    if not curated:
        return False
    item = memory_items_repo().get(item_id, reader=org_reader())
    return bool(item) and bool(curated & set(item.get("domain_ids") or []))


def _record(artifact: dict, revision: int | None) -> dict | None:
    from src.repositories import brain_pages_repo

    repo = brain_pages_repo()
    if repo.topic_by_artifact(str(artifact["id"])) is None or artifact.get("status") == TRASHED:
        return None
    shown = revision if revision is not None else artifact.get("head_version")
    if shown is None:
        return None
    return repo.page_record(str(artifact["id"]), int(shown))


def page_sentences(artifact: dict, revision: int | None) -> list[dict] | None:
    record = _record(artifact, revision)
    if not record:
        return None
    sentences = record.get("sentences") or {}
    return [
        {"id": str(sid), "text": str(sentences[sid].get("text") or "")}
        for sid in record.get("order") or []
        if sid in sentences
    ]


def source_card(user: dict, artifact: dict, sentence_id: str, revision: int | None) -> dict | None:
    from app.api.memory_review import chat_access
    from src.brain_pages.panel import evidence_rows
    from src.corporate_memory.evidence_links import chat_thread_ids, chats_by_id, conversation_url

    record = _record(artifact, revision)
    if not record:
        return None
    sentence = (record.get("sentences") or {}).get(sentence_id)
    if sentence is None:
        return None
    revisions = record.get("items") or {}
    received: list[tuple[str, list[dict]]] = []
    for item_id in dict.fromkeys(str(i) for i in sentence.get("item_ids") or []):
        if item_id not in revisions:
            continue
        rows = evidence_rows(user, item_id, int(revisions[item_id]))
        if rows is not None:
            received.append((item_id, rows))
    every = [row for _, rows in received for row in rows]
    shown = {item_id: _curates(user, item_id) for item_id, _ in received}
    chats = chats_by_id(chat_thread_ids(every), chat_access)
    reads = _reads_transcripts(user) if chats else False
    people = People()
    email = str(user.get("email") or "")
    sources = []
    seen: set[tuple[str, str, str]] = set()
    named: set[tuple[str, str]] = set()
    for item_id, rows in received:
        worded = [(row, their_words(row)) for row in rows]
        for row, words in sorted(worded, key=lambda pair: not pair[1]):
            person = str(row.get("user_id") or "")
            if not words and (not person or (item_id, person) in named):
                continue
            name = str(people.get(row.get("user_id")).get("name") or "").strip()
            quoted = shown[item_id] and bool(words)
            key = (item_id, person, " ".join((words or "").split()).casefold() if quoted else "")
            if key in seen:
                continue
            seen.add(key)
            named.add((item_id, person))
            sources.append(
                {
                    "who": name or None,
                    "when": row.get("conversation_end") or row.get("created_at"),
                    "their_words": words if quoted else None,
                    "conversation_url": conversation_url(
                        row, viewer_email=email, viewer_reads_transcripts=reads, chats=chats
                    ),
                }
            )
    first = received[0][0] if received else None
    review_url = REVIEW_URL + first if first is not None and _curates(user, first) else None
    return {"sources": sources, "review_url": review_url}
