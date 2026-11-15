from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote
from xml.sax.saxutils import escape

import httpx
from defusedxml import ElementTree

from src.directory.sources.hr import HrError, HrListing, HrRow, HrSettings
from src.directory.sources import hr as _hr

VERSION = "v45.0"
PAGE_SIZE = 100
FULL_EVERY = timedelta(hours=24)
MAX_PAGES = 5000
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
BSVC_NS = "urn:com.workday/bsvc"
WSSE_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
PASSWORD_TYPE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText"
RATE_WORDS = ("rate limit", "too many", "throttl")
PERMISSION_WORDS = ("not authorized", "not authorised", "permission", "access denied")
CREDENTIAL_WORDS = ("invalid username or password", "authentication")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kids(node, name: str) -> list:
    return [child for child in node if _local(child.tag) == name]


def _first(node, *path: str):
    current = [node]
    for name in path:
        current = [child for item in current for child in _kids(item, name)]
        if not current:
            return None
    return current[0]


def _either(node, fallback):
    return node if node is not None else fallback


def _text(node, *path: str) -> str | None:
    found = _first(node, *path) if path else node
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _flag(node, *path: str) -> bool:
    return (_text(node, *path) or "").lower() in ("1", "true")


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _ref_ids(node) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in node.iter():
        if _local(item.tag) == "ID" and item.text:
            kind = next((v for k, v in item.attrib.items() if _local(k) == "type"), "")
            out.setdefault(kind, item.text.strip())
    return out


def classify_fault(text: str) -> HrError:
    lowered = text.lower()
    if any(word in lowered for word in RATE_WORDS):
        return HrError("rate_limited", text)
    if any(word in lowered for word in CREDENTIAL_WORDS):
        return HrError("credentials_rejected", text)
    if any(word in lowered for word in PERMISSION_WORDS):
        return HrError("permission_missing", text)
    return HrError("soap_fault", text)


def fault_text(body: bytes) -> str | None:
    try:
        root = ElementTree.fromstring(body)
    except Exception:
        return None
    for item in root.iter():
        if _local(item.tag) == "faultstring" and item.text:
            return item.text.strip()[:500]
    return None


def envelope(username: str, password: str, operation: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<env:Envelope xmlns:env="{SOAP_NS}" xmlns:bsvc="{BSVC_NS}"><env:Header>'
        f'<wsse:Security env:mustUnderstand="1" xmlns:wsse="{WSSE_NS}"><wsse:UsernameToken>'
        f"<wsse:Username>{escape(username)}</wsse:Username>"
        f'<wsse:Password Type="{PASSWORD_TYPE}">{escape(password)}</wsse:Password>'
        f"</wsse:UsernameToken></wsse:Security></env:Header><env:Body>{operation}</env:Body></env:Envelope>"
    ).encode()


def get_workers_request(
    page: int,
    count: int,
    *,
    updated: tuple[datetime, datetime] | None = None,
    effective: tuple[date, date] | None = None,
    references: Sequence[str] = (),
    as_of: date | None = None,
) -> str:
    criteria = ""
    refs = ""
    if references:
        refs = (
            '<bsvc:Request_References bsvc:Skip_Non_Existing_Instances="true">'
            + "".join(
                f'<bsvc:Worker_Reference><bsvc:ID bsvc:type="WID">{escape(wid)}</bsvc:ID></bsvc:Worker_Reference>'
                for wid in references
            )
            + "</bsvc:Request_References>"
        )
    as_of_xml = f"<bsvc:As_Of_Effective_Date>{as_of.isoformat()}</bsvc:As_Of_Effective_Date>" if as_of else ""
    if updated is not None:
        criteria = (
            "<bsvc:Transaction_Log_Criteria_Data><bsvc:Transaction_Date_Range_Data>"
            f"<bsvc:Updated_From>{updated[0].strftime('%Y-%m-%dT%H:%M:%S.%fZ')}</bsvc:Updated_From>"
            f"<bsvc:Updated_Through>{updated[1].strftime('%Y-%m-%dT%H:%M:%S.%fZ')}</bsvc:Updated_Through>"
            "</bsvc:Transaction_Date_Range_Data></bsvc:Transaction_Log_Criteria_Data>"
        )
    elif effective is not None:
        criteria = (
            "<bsvc:Transaction_Log_Criteria_Data><bsvc:Transaction_Date_Range_Data>"
            f"<bsvc:Effective_From>{effective[0].isoformat()}</bsvc:Effective_From>"
            f"<bsvc:Effective_Through>{effective[1].isoformat()}</bsvc:Effective_Through>"
            "</bsvc:Transaction_Date_Range_Data></bsvc:Transaction_Log_Criteria_Data>"
        )
    return (
        f'<bsvc:Get_Workers_Request bsvc:version="{VERSION}">'
        f"{refs}<bsvc:Request_Criteria>{criteria}</bsvc:Request_Criteria>"
        f"<bsvc:Response_Filter>{as_of_xml}<bsvc:Page>{page}</bsvc:Page><bsvc:Count>{count}</bsvc:Count></bsvc:Response_Filter>"
        "<bsvc:Response_Group><bsvc:Include_Reference>1</bsvc:Include_Reference>"
        "<bsvc:Include_Personal_Information>1</bsvc:Include_Personal_Information>"
        "<bsvc:Include_Employment_Information>1</bsvc:Include_Employment_Information>"
        "<bsvc:Include_Organizations>1</bsvc:Include_Organizations>"
        "<bsvc:Include_Management_Chain_Data>1</bsvc:Include_Management_Chain_Data></bsvc:Response_Group>"
        "</bsvc:Get_Workers_Request>"
    )


def _status(data, today: date, show_future: bool) -> tuple[str, date | None, date | None]:
    status = _first(data, "Employment_Data", "Worker_Status_Data")
    if status is None:
        return "active", None, None
    start = _date(_text(status, "Hire_Date"))
    end = _date(_text(status, "Termination_Date")) if _flag(status, "Terminated") else None
    active = _flag(status, "Active")
    on_leave = _flag(status, "Leave_Status_Data", "On_Leave")
    if _flag(status, "Terminated") and (end is None or end <= today):
        return "terminated", start, end or today
    if not active and start is not None and start > today:
        return ("active" if show_future else "future"), start, end
    if not active and not _flag(status, "Terminated"):
        return "terminated", start, end or today
    return ("leave" if on_leave else "active"), start, end


def parse_worker(worker, today: date, show_future: bool) -> HrRow | None:
    data = _first(worker, "Worker_Data")
    if data is None:
        return None
    reference = _first(worker, "Worker_Reference")
    ids = _ref_ids(reference) if reference is not None else {}
    key = _text(data, "Worker_ID") or ids.get("Employee_ID") or ids.get("Contingent_Worker_ID")
    if not key:
        return None
    email = None
    for contact in _kids(_either(_first(data, "Personal_Data", "Contact_Data"), data), "Email_Address_Data"):
        usage = {v for item in contact.iter() if _local(item.tag) == "ID" for v in [(item.text or "").strip()]}
        if "WORK" in usage and _text(contact, "Email_Address"):
            email = _text(contact, "Email_Address")
            break
    name = _text(data, "Personal_Data", "Name_Data", "Legal_Name_Data", "Name_Detail_Data", "Formatted_Name")
    title = _text(data, "Employment_Data", "Worker_Job_Data", "Position_Data", "Business_Title")
    units: list[str] = []
    for org in _kids(_either(_first(data, "Organization_Data"), data), "Worker_Organization_Data"):
        detail = _first(org, "Organization_Data")
        if detail is None:
            continue
        kinds = {(i.text or "").strip() for i in detail.iter() if _local(i.tag) == "ID"}
        if "SUPERVISORY" in kinds and (unit_name := _text(detail, "Organization_Name")):
            units.append(unit_name)
    manager_ids: dict[str, str] = {}
    chain = _first(data, "Management_Chain_Data", "Worker_Supervisory_Management_Chain_Data")
    if chain is not None:
        managers = _kids(chain, "Management_Chain_Data")
        if managers:
            reference = _first(managers[-1], "Manager", "Worker_Reference")
            if reference is not None:
                found = _ref_ids(reference)
                if found.get("Employee_ID"):
                    manager_ids["employee_id"] = found["Employee_ID"]
                if found.get("WID"):
                    manager_ids["wid"] = found["WID"]
    status, start, end = _status(data, today, show_future)
    external = {"employee_id": key}
    if ids.get("WID"):
        external["wid"] = ids["WID"]
    return HrRow(
        key=key,
        email=email,
        name=name,
        title=title,
        unit_path=tuple(units) or None,
        manager_ids=manager_ids,
        employee_id=key,
        status=status,
        start_date=start,
        end_date=end,
        external_ids=external,
    )


def parse_page(body: bytes, today: date, show_future: bool) -> tuple[list[HrRow], int]:
    try:
        root = ElementTree.fromstring(body)
    except Exception as exc:
        raise HrError("bad_response", "The response was not valid XML.") from exc
    response = next((n for n in root.iter() if _local(n.tag) == "Get_Workers_Response"), None)
    if response is None:
        raise HrError("bad_response", "The response had no Get_Workers_Response.")
    pages = int(_text(response, "Response_Results", "Total_Pages") or 1)
    rows = []
    for worker in _kids(_either(_first(response, "Response_Data"), response), "Worker"):
        row = parse_worker(worker, today, show_future)
        if row is not None:
            rows.append(row)
    return rows, pages


class WorkdayClient:
    def __init__(self, settings: HrSettings, password: str, *, http: httpx.Client | None = None) -> None:
        if not settings.base_url or not settings.tenant or not settings.username:
            raise HrError("not_configured", "Workday needs base_url, tenant and username.")
        self.settings = settings
        self._password = password
        self._http = http
        self._owns = False
        self.requests = 0

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http, self._owns = _hr.http_client()
        return self._http

    def close(self) -> None:
        if self._owns and self._http is not None:
            self._http.close()
            self._http = None

    @property
    def url(self) -> str:
        return f"{self.settings.base_url}/ccx/service/{quote(self.settings.tenant or '', safe='')}/Human_Resources/{VERSION}"

    def post(self, operation: str) -> bytes:
        self.requests += 1
        payload = envelope(self.settings.username or "", self._password, operation)
        try:
            response = self._client().post(
                self.url,
                content=payload,
                headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""},
            )
        except Exception as exc:
            raise HrError("network", "The Workday host could not be reached.") from exc
        if response.status_code == 429:
            raise HrError("rate_limited", "Workday answered 429 Too Many Requests.")
        if response.status_code >= 400:
            text = fault_text(response.content)
            if text:
                raise classify_fault(text)
            raise HrError("server_error", f"Workday answered HTTP {response.status_code}.")
        return response.content

    def page(self, number: int, count: int = PAGE_SIZE, **criteria) -> bytes:
        return self.post(get_workers_request(number, count, **criteria))


def _read_all(
    client: WorkdayClient, today: date, show_future: bool, call: Callable, deadline: float, **criteria
) -> list[HrRow]:
    from app.auth.directory_sync import retry

    rows: list[HrRow] = []
    number = 1
    while True:
        retry.check_deadline(deadline, HrError("timeout", "The read used up its time."))
        body = call(lambda n=number: client.page(n, **criteria))
        page_rows, pages = parse_page(body, today, show_future)
        rows.extend(page_rows)
        if number >= pages or number >= MAX_PAGES:
            return rows
        if client.requests > client.settings.request_budget:
            raise HrError(
                "budget_exceeded",
                "The request budget of this source is used up for this run; the next run starts again from the first page.",
            )
        number += 1


def _future_of(rows: list[HrRow]) -> dict[str, str]:
    return {
        r.external_ids["wid"]: r.start_date.isoformat()
        for r in rows
        if r.status == "future" and r.start_date and r.external_ids.get("wid")
    }


def list_workers(
    settings: HrSettings,
    password: str,
    cursor: str | None,
    *,
    force_full: bool,
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
    http: httpx.Client | None = None,
    limit: int | None = None,
) -> HrListing:
    from app.auth.directory_sync import retry

    now = datetime.now(UTC)
    today = now.date()
    state: dict = {}
    if cursor:
        try:
            loaded = json.loads(cursor)
            state = loaded if isinstance(loaded, dict) else {}
        except ValueError:
            state = {}
    full_at = datetime.fromisoformat(state["full_at"]) if state.get("full_at") else None
    through = datetime.fromisoformat(state["through"]) if state.get("through") else None
    full = force_full or through is None or full_at is None or now - full_at >= FULL_EVERY
    client = WorkdayClient(settings, password, http=http)

    def call(fn):
        return retry.call(fn, deadline=deadline, sleep=sleep)

    try:
        if limit is not None:
            body = call(lambda: client.page(1, limit))
            rows, _ = parse_page(body, today, settings.show_future_hires)
            return HrListing(rows=rows[:limit], full=False, cursor=None, complete=False, requests=client.requests)
        if full:
            rows = _read_all(client, today, settings.show_future_hires, call, deadline)
            cursor_out = {"through": now.isoformat(), "full_at": now.isoformat(), "future": _future_of(rows)}
        else:
            assert through is not None and full_at is not None
            merged: dict[str, HrRow] = {}
            pending = {w: d for w, d in (state.get("future") or {}).items() if isinstance(w, str)}
            arrived = sorted(w for w, d in pending.items() if _date(d) is not None and _date(d) <= today)
            passes: list[dict] = [{"updated": (through, now)}, {"effective": (through.date(), today)}]
            passes += [
                {"references": arrived[i : i + PAGE_SIZE], "as_of": today} for i in range(0, len(arrived), PAGE_SIZE)
            ]
            for criteria in passes:
                for row in _read_all(client, today, settings.show_future_hires, call, deadline, **criteria):
                    merged[row.key] = row
            rows = list(merged.values())
            future = {w: d for w, d in pending.items() if w not in arrived}
            future.update(_future_of(rows))
            cursor_out = {"through": now.isoformat(), "full_at": full_at.isoformat(), "future": future}
        return HrListing(rows=rows, full=full, cursor=json.dumps(cursor_out), complete=full, requests=client.requests)
    finally:
        client.close()
