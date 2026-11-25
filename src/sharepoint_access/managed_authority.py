from __future__ import annotations


def managed_reader_authority_sql(reader: str, connection: str, original_access: str = "TRUE") -> str:
    authority = f"{reader}.authority"
    return f"""
        (({connection}.source_type <> 'sharepoint_documents' AND {authority} IS NULL) OR (
            {connection}.source_type = 'sharepoint_documents'
            AND {authority}->>'policy_key' = :managed_sp_policy
            AND {authority}->>'parent_connection_id' = CAST({connection}.config AS jsonb)->>'sharepoint_connection_id'
            AND {authority}->>'source_scope_id' = CAST({connection}.config AS jsonb)->>'source_scope_id'
            AND EXISTS (
                SELECT 1
                FROM source_connections sp_parent
                JOIN file_corpora sp_original
                  ON sp_original.id = {authority}->>'original_collection_id'
                 AND sp_original.deleted_at IS NULL
                JOIN user_external_identities sp_identity
                  ON sp_identity.user_id = {reader}.user_id
                 AND sp_identity.provider_type = 'entra_oidc'
                 AND lower(sp_identity.tenant_id) = {authority}->>'tenant_id'
                 AND lower(sp_identity.subject) = {reader}.subject
                 AND sp_identity.linked_at = CAST({authority}->>'linked_at' AS timestamptz)
                WHERE sp_parent.id = {authority}->>'parent_connection_id'
                  AND sp_parent.source_type = 'sharepoint'
                  AND lower(btrim(CAST(sp_parent.config AS jsonb)->>'tenant_id')) = {authority}->>'tenant_id'
                  AND COALESCE(jsonb_typeof(CAST(sp_parent.config AS jsonb)->'extraction'), 'object') = 'object'
                  AND COALESCE(
                      jsonb_typeof(CAST(sp_parent.config AS jsonb)#>'{{extraction,crawl}}'), 'object'
                  ) = 'object'
                  AND NULLIF(CAST(sp_parent.config AS jsonb)#>>'{{extraction,crawl,min_modified}}', '') IS NULL
                  AND COALESCE(
                      jsonb_typeof(CAST(sp_parent.config AS jsonb)->'retired_scope_collections'), 'object'
                  ) = 'object'
                  AND NOT jsonb_exists(
                      COALESCE(CAST(sp_parent.config AS jsonb)->'retired_scope_collections', '{{}}'::jsonb),
                      {authority}->>'source_scope_id'
                  )
                  AND COALESCE(jsonb_typeof(CAST(sp_parent.config AS jsonb)->'acl_zones'), 'array') = 'array'
                  AND ({original_access})
                  AND NOT EXISTS (
                      SELECT 1 FROM jsonb_array_elements(
                          CASE WHEN jsonb_typeof(CAST(sp_parent.config AS jsonb)->'acl_zones') = 'array'
                            THEN CAST(sp_parent.config AS jsonb)->'acl_zones' ELSE '[]'::jsonb END
                      ) AS zone
                      WHERE jsonb_typeof(zone) <> 'object'
                         OR (zone->>'parent_scope_id' = {authority}->>'source_scope_id' AND zone->>'status' = 'active')
                  )
                  AND (
                      SELECT count(*) = 1 AND bool_and(
                          scope->>'drive_id' = {authority}->>'drive_id'
                          AND scope->>'collection_id' = {authority}->>'original_collection_id'
                          AND scope - 'rel_root' = {authority}->'scope_config'
                      )
                      FROM jsonb_array_elements(
                          CASE WHEN jsonb_typeof(CAST(sp_parent.config AS jsonb)->'scopes') = 'array'
                            THEN CAST(sp_parent.config AS jsonb)->'scopes' ELSE '[]'::jsonb END
                      ) AS scope
                      WHERE scope->>'source_scope_id' = {authority}->>'source_scope_id'
                  )
            )
        ))
    """


def managed_reader_authority_params() -> dict[str, str | None]:
    from src.ingest.document_source_config import available_document_source_types

    if "sharepoint_documents" not in available_document_source_types():
        return {"managed_sp_policy": None}
    from src.ingest.sharepoint_document_scope import sharepoint_document_policy_key

    return {"managed_sp_policy": sharepoint_document_policy_key()}
