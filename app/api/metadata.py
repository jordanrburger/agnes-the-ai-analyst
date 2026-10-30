"""Column metadata API endpoints — CRUD and Keboola push."""

import asyncio
import logging
import os
import re
import time
from typing import List, Optional
from urllib.parse import urlsplit

import duckdb
import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.v2_catalog import invalidate_for_table
from app.auth.access import require_admin
from app.auth.dependencies import _get_db
from app.switches import switch_value
from cli.api_paths import encode_segment
from connectors.keboola.storage_api import (
    normalize_source_table,
    redact_storage_token,
    storage_path_segment,
    validate_storage_id,
)
from src.repositories import (
    column_metadata_repo,
    table_registry_repo,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["metadata"])


class ColumnMetadataItem(BaseModel):
    column_name: str
    basetype: Optional[str] = None
    description: Optional[str] = None
    confidence: str = "manual"


class ColumnMetadataSave(BaseModel):
    columns: List[ColumnMetadataItem]


@router.get("/api/admin/metadata/{table_id}")
async def get_table_metadata(
    table_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return column metadata for a table. Admin only."""
    repo = column_metadata_repo()
    columns = repo.list_for_table(table_id)
    return {"table_id": table_id, "columns": columns}


@router.post("/api/admin/metadata/{table_id}")
async def save_table_metadata(
    table_id: str,
    body: ColumnMetadataSave,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Save column metadata for a table. Admin only."""
    repo = column_metadata_repo()
    for item in body.columns:
        repo.save(
            table_id=table_id,
            column_name=item.column_name,
            basetype=item.basetype,
            description=item.description,
            confidence=item.confidence,
        )
    invalidate_for_table(table_id)
    return {"status": "ok", "count": len(body.columns)}


NATIVE_PUSH_SWITCH = "native_table_definition_push"
_STORAGE_REQUEST_TIMEOUT = 30
_DEFINITION_JOB_TIMEOUT = 120
_DEFINITION_JOB_POLL_INTERVAL = 1.0
_NO_DEFINITION_CHANGES = "No table definition changes were provided"


def _error_identifiers(resp: httpx.Response, token: str) -> str:
    try:
        error_body = resp.json()
    except ValueError:
        error_body = {}
    identifiers = []
    if isinstance(error_body, dict):
        for key in ("code", "exceptionId"):
            value = error_body.get(key)
            if (
                isinstance(value, str)
                and re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", value)
                and (not token or token not in value)
            ):
                identifiers.append(f"{key}={value}")
    return f" ({', '.join(identifiers)})" if identifiers else ""


async def _put_column_descriptions(
    client: httpx.AsyncClient,
    stack_url: str,
    source_table: str,
    token: str,
    description_columns: list,
) -> Optional[str]:
    headers = {"X-StorageApi-Token": token}
    host = urlsplit(stack_url).hostname or ""
    url = f"{stack_url}/v2/storage/branch/default/tables/{encode_segment(source_table)}/definition"
    try:
        resp = await client.put(
            url,
            headers=headers,
            json={"columns": description_columns, "isDescriptionSystemManaged": False},
            timeout=_STORAGE_REQUEST_TIMEOUT,
        )
        if resp.status_code == 400 and _NO_DEFINITION_CHANGES in resp.text:
            return None
        if resp.status_code not in (200, 201, 202):
            logger.warning(
                "definition push failed on %s with HTTP %s: %s",
                host,
                resp.status_code,
                redact_storage_token(resp.text, token, 500),
            )
            return f"{resp.status_code}{_error_identifiers(resp, token)}"
        job = resp.json()
        job_id = job.get("id") if isinstance(job, dict) else None
        status = job.get("status") if isinstance(job, dict) else None
        deadline = time.monotonic() + _DEFINITION_JOB_TIMEOUT
        while status not in ("success", "error"):
            if job_id is None or time.monotonic() >= deadline:
                return "storage job did not finish in time"
            await asyncio.sleep(_DEFINITION_JOB_POLL_INTERVAL)
            job_resp = await client.get(
                f"{stack_url}/v2/storage/jobs/{storage_path_segment(str(job_id))}",
                headers=headers,
                timeout=_STORAGE_REQUEST_TIMEOUT,
            )
            if job_resp.status_code != 200:
                return f"job status {job_resp.status_code}"
            job = job_resp.json()
            if not isinstance(job, dict):
                return "unexpected response"
            status = job.get("status")
        if status == "error":
            logger.warning(
                "definition push job %s failed on %s: %s",
                job_id,
                host,
                redact_storage_token(str(job.get("error") or ""), token, 500),
            )
            return "storage job failed"
        return None
    except httpx.RequestError as e:
        error_type = type(e).__name__
        logger.warning("definition push failed on %s: request failed (%s)", host, error_type)
        return f"request error — {error_type}"
    except ValueError:
        return "unexpected response"


async def _push_via_column_metadata(
    columns: list,
    source_table: str,
    stack_url: str,
    token: str,
) -> dict:
    pushed = 0
    errors = []

    async with httpx.AsyncClient() as client:
        for col in columns:
            column_name = col["column_name"]
            metadata_payload = []

            if col.get("basetype"):
                metadata_payload.append({"key": "KBC.datatype.basetype", "value": col["basetype"]})
            if col.get("description"):
                metadata_payload.append({"key": "KBC.description", "value": col["description"]})

            if not metadata_payload:
                continue

            try:
                column_segment = storage_path_segment(validate_storage_id(column_name))
            except ValueError:
                errors.append(f"{column_name!r}: not a valid Keboola column name")
                continue

            endpoint = f"{stack_url}/v2/storage/tables/{encode_segment(source_table)}/columns/{column_segment}/metadata"
            try:
                resp = await client.post(
                    endpoint,
                    headers={"X-StorageApi-Token": token},
                    json={"provider": "ai-metadata-enrichment", "metadata": metadata_payload},
                    timeout=_STORAGE_REQUEST_TIMEOUT,
                )
                if resp.status_code in (200, 201):
                    pushed += 1
                else:
                    try:
                        error_body = resp.json()
                    except ValueError:
                        error_body = {}
                    error_identifiers = []
                    if isinstance(error_body, dict):
                        for key in ("code", "exceptionId"):
                            value = error_body.get(key)
                            if (
                                isinstance(value, str)
                                and re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", value)
                                and (not token or token not in value)
                            ):
                                error_identifiers.append(f"{key}={value}")
                    detail = f" ({', '.join(error_identifiers)})" if error_identifiers else ""
                    errors.append(f"{column_name}: {resp.status_code}{detail}")
                    logger.warning(
                        "metadata push failed for column %s on %s with HTTP %s: %s",
                        column_name,
                        urlsplit(stack_url).hostname or "",
                        resp.status_code,
                        redact_storage_token(resp.text, token, 500),
                    )
            except httpx.RequestError as e:
                error_type = type(e).__name__
                errors.append(f"{column_name}: request error — {error_type}")
                logger.warning(
                    "metadata push failed for column %s on %s: request failed (%s)",
                    column_name,
                    urlsplit(stack_url).hostname or "",
                    error_type,
                )

    result = {"status": "ok", "pushed": pushed}
    if errors:
        result["errors"] = errors
    return result


@router.post("/api/admin/metadata/{table_id}/push")
async def push_metadata_to_source(
    table_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Push column metadata to Keboola Storage API. Admin only."""
    registry_repo = table_registry_repo()
    table = registry_repo.get(table_id)
    if not table:
        raise HTTPException(status_code=404, detail=f"Table not found: {table_id}")

    source_type = table.get("source_type", "")
    if source_type != "keboola":
        raise HTTPException(
            status_code=400,
            detail=f"Push is only supported for keboola tables (table source_type={source_type!r})",
        )

    # The Storage API addresses a table by its FULL id (`<bucket>.<table>`), and
    # the registry stores the bucket separately — so `source_table` alone is only
    # a valid tableId for a legacy wizard row that still carries the prefix. For
    # a correctly registered row the URL came out as
    # `/v2/storage/tables/orders/columns/...` with no bucket at all. The exact
    # inverse of the doubled-prefix bug this PR fixes, and it only ever worked on
    # the rows that were themselves wrong (Devin Review on #1189).
    _bucket = table.get("bucket") or ""
    _bare = normalize_source_table(_bucket, table.get("source_table") or table_id)
    source_table = f"{_bucket}.{_bare}" if _bucket else _bare
    stack_url = os.environ.get("KBC_STACK_URL", "").rstrip("/")
    token = os.environ.get("KBC_STORAGE_TOKEN", "")

    if not stack_url or not token:
        raise HTTPException(
            status_code=500,
            detail="KBC_STACK_URL and KBC_STORAGE_TOKEN must be set",
        )

    metadata_repo = column_metadata_repo()
    columns = metadata_repo.list_for_table(table_id)
    if not columns:
        return {"status": "ok", "pushed": 0, "message": "No column metadata to push"}

    if not switch_value(NATIVE_PUSH_SWITCH):
        return await _push_via_column_metadata(columns, source_table, stack_url, token)

    pushed = 0
    errors = []
    headers = {"X-StorageApi-Token": token}
    table_url = f"{stack_url}/v2/storage/tables/{encode_segment(source_table)}"

    async with httpx.AsyncClient() as client:
        try:
            detail_resp = await client.get(table_url, headers=headers, timeout=_STORAGE_REQUEST_TIMEOUT)
        except httpx.RequestError as e:
            error_type = type(e).__name__
            logger.warning(
                "metadata push could not read the table on %s: request failed (%s)",
                urlsplit(stack_url).hostname or "",
                error_type,
            )
            return {"status": "ok", "pushed": 0, "errors": [f"table detail: request error — {error_type}"]}
        if detail_resp.status_code != 200:
            logger.warning(
                "metadata push could not read the table on %s: HTTP %s: %s",
                urlsplit(stack_url).hostname or "",
                detail_resp.status_code,
                redact_storage_token(detail_resp.text, token, 500),
            )
            return {"status": "ok", "pushed": 0, "errors": [f"table detail: {detail_resp.status_code}"]}
        try:
            detail = detail_resp.json()
        except ValueError:
            detail = None
        if not isinstance(detail, dict):
            return {"status": "ok", "pushed": 0, "errors": ["table detail: unexpected response"]}

        is_typed = bool(detail.get("isTyped"))
        table_columns = {c for c in detail.get("columns") or [] if isinstance(c, str)}

        description_columns = []
        rejected_columns = set()
        for col in columns:
            column_name = col["column_name"]
            try:
                validate_storage_id(column_name)
            except ValueError:
                errors.append(f"{column_name!r}: not a valid Keboola column name")
                continue
            if col.get("description") and column_name not in table_columns:
                errors.append(f"{column_name}: not a column of {source_table}")
                rejected_columns.add(column_name)
                continue
            if col.get("description"):
                description_columns.append({"name": column_name, "description": col["description"]})

        if description_columns:
            definition_error = await _put_column_descriptions(
                client, stack_url, source_table, token, description_columns
            )
            if definition_error is None:
                pushed += len(description_columns)
            else:
                errors.append(f"column descriptions: {definition_error}")

        if not is_typed:
            for col in columns:
                column_name = col["column_name"]
                if not col.get("basetype") or column_name in rejected_columns:
                    continue
                try:
                    column_segment = storage_path_segment(validate_storage_id(column_name))
                except ValueError:
                    continue
                endpoint = f"{table_url}/columns/{column_segment}/metadata"
                try:
                    resp = await client.post(
                        endpoint,
                        headers=headers,
                        json={
                            "provider": "ai-metadata-enrichment",
                            "metadata": [{"key": "KBC.datatype.basetype", "value": col["basetype"]}],
                        },
                        timeout=_STORAGE_REQUEST_TIMEOUT,
                    )
                    if resp.status_code in (200, 201):
                        pushed += 1
                    else:
                        errors.append(f"{column_name}: {resp.status_code}{_error_identifiers(resp, token)}")
                        logger.warning(
                            "metadata push failed for column %s on %s with HTTP %s: %s",
                            column_name,
                            urlsplit(stack_url).hostname or "",
                            resp.status_code,
                            redact_storage_token(resp.text, token, 500),
                        )
                except httpx.RequestError as e:
                    error_type = type(e).__name__
                    errors.append(f"{column_name}: request error — {error_type}")
                    logger.warning(
                        "metadata push failed for column %s on %s: request failed (%s)",
                        column_name,
                        urlsplit(stack_url).hostname or "",
                        error_type,
                    )

    result = {"status": "ok", "pushed": pushed}
    if errors:
        result["errors"] = errors
    return result
