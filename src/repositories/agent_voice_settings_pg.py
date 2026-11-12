from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

_COLUMNS = "agent_id, enabled, voice_name, language_hint, twilio_number, updated_at, updated_by, require_pin"


class TwilioNumberTaken(Exception):
    pass


def _defaults(agent_id: str) -> dict[str, Any]:
    return {
        "agent_id": agent_id,
        "enabled": False,
        "voice_name": None,
        "language_hint": "auto",
        "twilio_number": None,
        "updated_at": None,
        "updated_by": None,
        "require_pin": False,
    }


class AgentVoiceSettingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, agent_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_voice_settings WHERE agent_id = :a"), {"a": agent_id}
            ).first()
        return _defaults(agent_id) if row is None else dict(row._mapping)

    def upsert(
        self,
        agent_id: str,
        *,
        enabled: bool,
        voice_name: str | None,
        language_hint: str,
        twilio_number: str | None,
        updated_by: str,
        require_pin: bool | None = None,
    ) -> dict[str, Any]:
        try:
            with self._engine.begin() as conn:
                row = conn.execute(
                    sa.text(
                        f"""INSERT INTO agent_voice_settings
                              (agent_id, enabled, voice_name, language_hint, twilio_number, updated_at, updated_by,
                               require_pin)
                            VALUES (:a, :en, :vn, :lh, :tn, :now, :ub, COALESCE(:rp, false))
                            ON CONFLICT (agent_id) DO UPDATE SET
                              enabled = EXCLUDED.enabled,
                              voice_name = EXCLUDED.voice_name,
                              language_hint = EXCLUDED.language_hint,
                              twilio_number = EXCLUDED.twilio_number,
                              updated_at = EXCLUDED.updated_at,
                              updated_by = EXCLUDED.updated_by,
                              require_pin = COALESCE(:rp, agent_voice_settings.require_pin)
                            RETURNING {_COLUMNS}"""
                    ),
                    {
                        "a": agent_id,
                        "en": enabled,
                        "vn": voice_name,
                        "lh": language_hint,
                        "tn": twilio_number,
                        "now": datetime.now(UTC),
                        "ub": updated_by,
                        "rp": require_pin,
                    },
                ).one()
        except IntegrityError as exc:
            if "uq_agent_voice_settings_twilio_number" in str(exc.orig):
                raise TwilioNumberTaken(twilio_number) from exc
            raise
        return dict(row._mapping)

    def by_twilio_number(self, e164: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_voice_settings WHERE twilio_number = :n"), {"n": e164}
            ).first()
        return None if row is None else dict(row._mapping)

    def enabled_agent_ids(self) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT agent_id FROM agent_voice_settings WHERE enabled")).all()
        return {str(r[0]) for r in rows}
