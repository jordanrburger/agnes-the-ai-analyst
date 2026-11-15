from __future__ import annotations

from typing import TYPE_CHECKING
from xml.sax.saxutils import escape

from defusedxml import ElementTree

from scripts.dev.directory_mocks import common
from scripts.dev.directory_mocks.common import Response
from scripts.dev.directory_mocks.world import Person, World, parse_time

if TYPE_CHECKING:
    from scripts.dev.directory_mocks.state import Mock

SOURCES = (
    "https://community.workday.com/sites/default/files/file-hosting/productionapi/Human_Resources/v45.0/Get_Workers.html",
    "https://learn.microsoft.com/en-us/entra/identity/app-provisioning/workday-integration-reference",
    "https://learn.microsoft.com/en-us/entra/identity/app-provisioning/workday-attribute-reference",
    "https://doc.workday.com/admin-guide/en-us/manage-workday/tenant-configuration/it-administrator-resources/limitations-and-availability/dan1370797408285.html",
)
NS = "urn:com.workday/bsvc"
ENVELOPE_NS = "http://schemas.xmlsoap.org/soap/envelope/"
MAX_COUNT = 100
VERSION = "v45.0"
PERMISSION_FAULT = "Processing error occurred. The task submitted is not authorized."
RATE_FAULT = "Processing error occurred. The request rate limit has been exceeded."
AUTH_FAULT = "Invalid username or password"
CLOSED_STATUSES = ("disabled", "soft_deleted", "hard_deleted")


def fault(faultcode: str, faultstring: str, status: int = 500) -> Response:
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<SOAP-ENV:Envelope xmlns:SOAP-ENV="{ENVELOPE_NS}"><SOAP-ENV:Body><SOAP-ENV:Fault>'
        f"<faultcode>{escape(faultcode)}</faultcode><faultstring>{escape(faultstring)}</faultstring>"
        f'<detail><wd:Validation_Fault xmlns:wd="{NS}"><wd:Validation_Error>'
        f"<wd:Message>{escape(faultstring)}</wd:Message><wd:Detail_Message>{escape(faultstring)}</wd:Detail_Message>"
        "<wd:Xpath/></wd:Validation_Error></wd:Validation_Fault></detail>"
        "</SOAP-ENV:Fault></SOAP-ENV:Body></SOAP-ENV:Envelope>"
    )
    return status, {"Content-Type": "text/xml; charset=utf-8"}, body.encode()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(node, *path: str):
    current = [node]
    for name in path:
        current = [child for item in current for child in item if _local(child.tag) == name]
    return current[0] if current else None


def _text(node, *path: str) -> str | None:
    found = _find(node, *path)
    return (found.text or "").strip() if found is not None and found.text else None


def _credentials(root) -> tuple[str | None, str | None]:
    header = _find(root, "Header")
    if header is None:
        return None, None
    token = None
    for security in header:
        if _local(security.tag) == "Security":
            token = _find(security, "UsernameToken")
    if token is None:
        return None, None
    return _text(token, "Username"), _text(token, "Password")


def _el(name: str, value: object) -> str:
    return f"<wd:{name}>{escape(str(value))}</wd:{name}>"


def _id(kind: str, value: str) -> str:
    return f'<wd:ID wd:type="{kind}">{escape(value)}</wd:ID>'


def end_date_of(world: World, person: Person) -> str | None:
    if person.hr_end_date:
        return person.hr_end_date
    return world.today() if person.status in CLOSED_STATUSES else None


def _worker_xml(world: World, person: Person) -> str:
    manager = world.manager_of(person)
    end_date = end_date_of(world, person)
    gone = bool(end_date and end_date <= world.today())
    active = 0 if (gone or world.hr_future(person)) else 1
    orgs = "".join(
        "<wd:Worker_Organization_Data><wd:Organization_Data>"
        + _el("Organization_Reference_ID", unit.id.upper())
        + _el("Organization_Name", unit.name)
        + "<wd:Organization_Type_Reference>"
        + _id("Organization_Type_ID", "SUPERVISORY")
        + "</wd:Organization_Type_Reference></wd:Organization_Data></wd:Worker_Organization_Data>"
        for unit in world.unit_path(person.unit)
    )
    chain = ""
    if manager is not None:
        chain = (
            "<wd:Management_Chain_Data><wd:Worker_Supervisory_Management_Chain_Data><wd:Management_Chain_Data>"
            "<wd:Manager><wd:Worker_Reference>"
            + _id("WID", manager.wid)
            + _id("Employee_ID", manager.employee_id)
            + "</wd:Worker_Reference></wd:Manager></wd:Management_Chain_Data>"
            "</wd:Worker_Supervisory_Management_Chain_Data></wd:Management_Chain_Data>"
        )
    return (
        "<wd:Worker><wd:Worker_Reference>"
        + _id("WID", person.wid)
        + _id("Employee_ID", person.employee_id)
        + "</wd:Worker_Reference><wd:Worker_Data>"
        + _el("Worker_ID", person.employee_id)
        + "<wd:Personal_Data><wd:Name_Data><wd:Legal_Name_Data><wd:Name_Detail_Data>"
        + _el("First_Name", person.first)
        + _el("Last_Name", person.last)
        + _el("Formatted_Name", person.name)
        + "</wd:Name_Detail_Data></wd:Legal_Name_Data></wd:Name_Data>"
        "<wd:Contact_Data><wd:Email_Address_Data>"
        + _el("Email_Address", person.mail)
        + '<wd:Usage_Data wd:Public="1"><wd:Type_Data wd:Primary="1"><wd:Type_Reference>'
        + _id("Communication_Usage_Type_ID", "WORK")
        + "</wd:Type_Reference></wd:Type_Data></wd:Usage_Data></wd:Email_Address_Data></wd:Contact_Data>"
        "</wd:Personal_Data><wd:Employment_Data><wd:Worker_Job_Data><wd:Position_Data>"
        + _el("Business_Title", person.title)
        + "</wd:Position_Data></wd:Worker_Job_Data><wd:Worker_Status_Data>"
        + _el("Active", active)
        + _el("Hire_Date", person.hire_date)
        + _el("Terminated", 1 if end_date else 0)
        + (_el("Termination_Date", end_date) if end_date else "")
        + (_el("Termination_Last_Day_of_Work", end_date) if end_date else "")
        + "<wd:Leave_Status_Data>"
        + _el("On_Leave", 1 if person.leave else 0)
        + "</wd:Leave_Status_Data>"
        + _el("Rehire", 1 if person.wid_gen else 0)
        + "</wd:Worker_Status_Data></wd:Employment_Data><wd:Organization_Data>"
        + orgs
        + "</wd:Organization_Data>"
        + chain
        + "</wd:Worker_Data></wd:Worker>"
    )


def _in_effective(person: Person, lower: str | None, upper: str | None) -> bool:
    dates = [d for d in (person.hire_date, person.hr_end_date) if d]
    return any((lower is None or d >= lower) and (upper is None or d <= upper) for d in dates)


def _select(world: World, criteria) -> list[Person]:
    workers = sorted(world.hr_workers(), key=lambda p: p.employee_id)
    if criteria is None:
        return workers
    updated_from = _text(criteria, "Updated_From")
    updated_through = _text(criteria, "Updated_Through")
    effective_from = _text(criteria, "Effective_From")
    effective_through = _text(criteria, "Effective_Through")
    if updated_from or updated_through:
        lower = parse_time(updated_from) if updated_from else None
        upper = parse_time(updated_through) if updated_through else None
        return [p for p in workers if (lower is None or p.updated >= lower) and (upper is None or p.updated <= upper)]
    if effective_from or effective_through:
        lower_day = effective_from[:10] if effective_from else None
        upper_day = effective_through[:10] if effective_through else None
        return [p for p in workers if _in_effective(p, lower_day, upper_day)]
    return workers


def _authorise(mock: Mock, root) -> Response | None:
    flags = mock.flags["workday"]
    username, password = _credentials(root)
    if not username or not password or "@" not in username:
        return fault("SOAP-ENV:Client.authenticationError", AUTH_FAULT)
    limit = flags.get("rate_limit")
    if limit and limit["remaining"] > 0:
        limit["remaining"] -= 1
        return fault("SOAP-ENV:Server.processingError", RATE_FAULT)
    if flags.get("bad_permission"):
        return fault("SOAP-ENV:Client.validationError", PERMISSION_FAULT)
    return None


def _get_workers(mock: Mock, request) -> Response:
    world = mock.world
    criteria = _find(request, "Request_Criteria", "Transaction_Log_Criteria_Data", "Transaction_Date_Range_Data")
    people = _select(world, criteria)
    references = _find(request, "Request_References")
    if references is not None:
        wanted = {(i.text or "").strip() for i in references.iter() if _local(i.tag) == "ID"}
        people = [p for p in world.hr_workers() if p.wid in wanted]
    response_filter = _find(request, "Response_Filter")
    page = 1
    requested = None
    if response_filter is not None:
        page = max(int(_text(response_filter, "Page") or 1), 1)
        requested = _text(response_filter, "Count")
    size = common.page_size(requested, mock.flags["workday"], MAX_COUNT, default=MAX_COUNT)
    pages = max((len(people) + size - 1) // size, 1)
    chunk = people[(page - 1) * size : page * size]
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<env:Envelope xmlns:env="{ENVELOPE_NS}"><env:Body>'
        f'<wd:Get_Workers_Response xmlns:wd="{NS}" wd:version="{VERSION}">'
        f"<wd:Response_Filter>{_el('Page', page)}{_el('Count', size)}</wd:Response_Filter>"
        f"<wd:Response_Results>{_el('Total_Results', len(people))}{_el('Total_Pages', pages)}"
        f"{_el('Page_Results', len(chunk))}{_el('Page', page)}</wd:Response_Results>"
        "<wd:Response_Data>" + "".join(_worker_xml(world, p) for p in chunk) + "</wd:Response_Data>"
        "</wd:Get_Workers_Response></env:Body></env:Envelope>"
    )
    return 200, {"Content-Type": "text/xml; charset=utf-8"}, body.encode()


def _rest_denied(mock: Mock) -> Response | None:
    limit = mock.flags["workday"].get("rate_limit")
    if limit and limit["remaining"] > 0:
        limit["remaining"] -= 1
        return common.json_response(
            429, {"error": "Too Many Requests", "errors": [{"error": "rate_limit_exceeded", "code": "429"}]}
        )
    return None


def handle(mock: Mock, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> Response:
    if "/ccx/api/" in path:
        return _rest_denied(mock) or common.json_response(404, {"error": "Not Found"})
    if method != "POST" or "/ccx/service/" not in path or "/Human_Resources/" not in path:
        return fault("SOAP-ENV:Client.validationError", "Unknown service operation", 404)
    try:
        root = ElementTree.fromstring(body)
    except Exception:
        return fault("SOAP-ENV:Client.validationError", "Invalid XML request")
    denied = _authorise(mock, root)
    if denied is not None:
        return denied
    operation = _find(root, "Body")
    request = operation[0] if operation is not None and len(operation) else None
    if request is None or _local(request.tag) != "Get_Workers_Request":
        return fault("SOAP-ENV:Client.validationError", "Unsupported operation")
    return _get_workers(mock, request)
