from __future__ import annotations


def attr_ctes(*, with_status: bool = False, with_claim_id: bool = False) -> list[str]:
    status_columns = ", cc.provisional" if with_status else ""
    claim_column = "cc.claim_id, " if with_claim_id else ""
    winning_claim = "ak.claim_id, " if with_claim_id else ""
    winning_columns = ", ak.provisional" if with_status else ""
    status_aggregates = ", bool_and(provisional) AS provisional" if with_status else ""
    candidates = "attr_pref" if with_status else "attr_kv"
    single_json = "jsonb_build_object('value', single_value, 'document_date', to_jsonb(rep_date))"
    conflicted_json = "jsonb_build_object('conflicted', true, 'values', values_agg)"
    if with_status:
        marker = "jsonb_build_object('provisional', true)"
        single_json = f"{single_json} || CASE WHEN provisional THEN {marker} ELSE '{{}}'::jsonb END"
        conflicted_json = (
            f"{conflicted_json} || CASE WHEN provisional THEN "
            "jsonb_build_object('provisional', true) ELSE '{}'::jsonb END"
        )
    parts = [
        f"""attr_kv AS (
            SELECT {claim_column}cc.subject_id, kv.key, kv.value, cc.document_date{status_columns}
            FROM counted_claims cc
            CROSS JOIN LATERAL jsonb_each(cc.attrs) AS kv(key, value)
        )""",
    ]
    if with_status:
        parts.append(
            """attr_pref AS (
            SELECT ak.* FROM (
                SELECT a.*, bool_and(a.provisional) OVER (PARTITION BY a.subject_id, a.key) AS only_provisional
                FROM attr_kv a
            ) ak
            WHERE NOT ak.provisional OR ak.only_provisional
        )"""
        )
    parts += [
        f"""key_maxdate AS (
            SELECT subject_id, key, MAX(document_date) AS max_dated
            FROM {candidates}
            WHERE document_date IS NOT NULL
            GROUP BY subject_id, key
        )""",
        f"""winning AS (
            SELECT {winning_claim}ak.subject_id, ak.key, ak.value, ak.document_date{winning_columns}
            FROM {candidates} ak
            LEFT JOIN key_maxdate kmd ON kmd.subject_id = ak.subject_id AND kmd.key = ak.key
            WHERE (kmd.max_dated IS NOT NULL AND ak.document_date = kmd.max_dated)
               OR (kmd.max_dated IS NULL)
        )""",
        f"""attr_proj AS (
            SELECT subject_id, key,
                   COUNT(DISTINCT value) AS n_distinct,
                   MAX(document_date) AS rep_date,
                   jsonb_agg(DISTINCT value) AS values_agg,
                   (array_agg(value))[1] AS single_value{status_aggregates}
            FROM winning
            GROUP BY subject_id, key
        )""",
        f"""attr_value_json AS (
            SELECT subject_id, key,
                CASE WHEN n_distinct = 1
                    THEN {single_json}
                    ELSE {conflicted_json}
                END AS proj
            FROM attr_proj
        )""",
        """subject_attrs AS (
            SELECT subject_id, jsonb_object_agg(key, proj) AS attrs
            FROM attr_value_json
            GROUP BY subject_id
        )""",
    ]
    return parts
