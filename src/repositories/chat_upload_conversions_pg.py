from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class ChatUploadConversionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def delete(self, upload_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM chat_upload_conversions WHERE upload_id = :id"), {"id": upload_id})

    def delete_for_chat(self, chat_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM chat_upload_conversions WHERE chat_id = :id"), {"id": chat_id})
