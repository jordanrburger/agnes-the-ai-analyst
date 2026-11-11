from __future__ import annotations

import re

import sqlalchemy as sa
from sqlalchemy.engine import Connection

USER_COLUMN_PATTERN = re.compile(
    r"user_id|.+_user_id|owner_id|.+_by|.+_by_user|actor.*|principal_.+|.*email.*|.+_emails"
    r"|.+_by_id|owner|.+_owner|author_id|subject|user_(low|high)|.+_user_ids|recipients"
    r"|(.+_)?(submitter|requester|reviewer|assignee|approver|creator|member|participant|recipient|sender|invitee"
    r"|inviter|voter|caller|viewer|reader|grantee|person|account|asker|answerer|decider|editor|uploader|initiator"
    r"|delegate|deputy|operator|contact|mentioned|signer)_ids?"
)

_FK_COLUMNS = sa.text(
    """
    SELECT src.relname AS table_name, src_col.attname AS column_name
    FROM pg_constraint con
    JOIN pg_class src ON src.oid = con.conrelid
    JOIN pg_namespace ns ON ns.oid = src.relnamespace
    JOIN pg_class dst ON dst.oid = con.confrelid
    JOIN LATERAL unnest(con.conkey, con.confkey) AS k(src_attnum, dst_attnum) ON true
    JOIN pg_attribute src_col ON src_col.attrelid = con.conrelid AND src_col.attnum = k.src_attnum
    JOIN pg_attribute dst_col ON dst_col.attrelid = con.confrelid AND dst_col.attnum = k.dst_attnum
    WHERE con.contype = 'f'
      AND ns.nspname = 'public'
      AND dst.relname = 'users'
      AND dst_col.attname = 'id'
    ORDER BY 1, 2
    """
)

_BASE_TABLE_COLUMNS = sa.text(
    """
    SELECT c.table_name, c.column_name, c.data_type
    FROM information_schema.columns c
    JOIN information_schema.tables t
      ON t.table_schema = c.table_schema AND t.table_name = c.table_name
    WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
    ORDER BY 1, 2
    """
)


def fk_user_id_columns(conn: Connection) -> list[tuple[str, str]]:
    return sorted({(row.table_name, row.column_name) for row in conn.execute(_FK_COLUMNS)})


def candidate_user_columns(conn: Connection) -> list[tuple[str, str]]:
    return [
        (row.table_name, row.column_name)
        for row in conn.execute(_BASE_TABLE_COLUMNS)
        if row.table_name != "users" and USER_COLUMN_PATTERN.fullmatch(row.column_name)
    ]


def json_columns(conn: Connection) -> list[tuple[str, str]]:
    return [
        (row.table_name, row.column_name)
        for row in conn.execute(_BASE_TABLE_COLUMNS)
        if row.data_type in ("json", "jsonb")
    ]
