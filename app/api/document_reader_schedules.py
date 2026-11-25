from fastapi import APIRouter, Depends

from app.auth.access import require_admin
from src.ingest.document_reader_scheduling import run_due_document_readers

router = APIRouter(prefix="/api/admin/document-reader-schedules", tags=["admin"])


@router.post("/run-due", dependencies=[Depends(require_admin)])
def dispatch_due_document_readers() -> dict[str, int]:
    return run_due_document_readers()
