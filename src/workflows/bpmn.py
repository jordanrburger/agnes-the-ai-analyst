from __future__ import annotations

import io
import json
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as SafeET  # type: ignore[import-untyped]
from defusedxml.common import DefusedXmlException  # type: ignore[import-untyped]

from src.workflows.dsl import MAX_DOCUMENT_DEPTH, MAX_FORK_BRANCHES, MAX_LOOP_ITERATIONS, MAX_SWITCH_CASES
from src.workflows.validator import iter_steps

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
MAX_BPMN_BYTES = 1024 * 1024
MAX_BPMN_ELEMENTS = 5000
MAX_BPMN_DEPTH = 40
MAX_ATTRIBUTES_PER_ELEMENT = 50
MAX_ATTRIBUTES_TOTAL = 20000
MAX_NAME_CHARS = 100
MAX_NAMESPACE_CHARS = 100

PLACEHOLDER = {"person": "unassigned", "agent": "unassigned"}
AGENT_OUTPUT = {"answer": "string"}

_RESERVED_NAMES = frozenset({"bindings", "run", "item", "choice", "output"})

_TASKS = frozenset(
    {
        "task",
        "userTask",
        "manualTask",
        "serviceTask",
        "scriptTask",
        "sendTask",
        "receiveTask",
        "businessRuleTask",
        "callActivity",
        "subProcess",
        "adHocSubProcess",
        "transaction",
    }
)
_EVENTS = frozenset({"startEvent", "endEvent", "intermediateCatchEvent", "intermediateThrowEvent", "boundaryEvent"})
_GATEWAYS = frozenset(
    {"exclusiveGateway", "inclusiveGateway", "parallelGateway", "eventBasedGateway", "complexGateway"}
)
_FLOW_NODES = _TASKS | _EVENTS | _GATEWAYS
_EXCLUSIVE_LIKE = frozenset({"exclusiveGateway", "inclusiveGateway", "eventBasedGateway", "complexGateway"})
_SUBPROCESSES = frozenset({"subProcess", "adHocSubProcess", "transaction"})
_HUMAN_TASKS = frozenset({"task", "userTask", "manualTask"})
_AUTOMATED_TASKS = frozenset({"serviceTask", "scriptTask", "sendTask", "businessRuleTask"})
_ARTIFACTS = frozenset(
    {
        "textAnnotation",
        "association",
        "group",
        "dataObject",
        "dataObjectReference",
        "dataStoreReference",
        "messageFlow",
    }
)
_SILENT = frozenset(
    {
        "documentation",
        "extensionElements",
        "incoming",
        "outgoing",
        "ioSpecification",
        "dataInputAssociation",
        "dataOutputAssociation",
        "property",
        "resourceRole",
        "performer",
        "humanPerformer",
        "potentialOwner",
        "standardLoopCharacteristics",
        "multiInstanceLoopCharacteristics",
        "auditing",
        "monitoring",
        "categoryValueRef",
        "conditionExpression",
        "script",
        "flowNodeRef",
        "laneSet",
        "sequenceFlow",
        "text",
        "participantMultiplicity",
    }
)
_TYPE_TOKENS = frozenset({"string", "int", "integer", "number", "bool", "boolean", "any"})
_TAG_END = re.compile(r"""[^>"']*(?:(?:"[^"]*"|'[^']*')[^>"']*)*>""")
_ATTRIBUTE = re.compile(r"\s*([^\s=/>]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
_BIGNUM = 10**6
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class BpmnImportError(ValueError):
    pass


@dataclass
class BpmnImport:
    draft: dict[str, Any]
    report: dict[str, Any]


@dataclass
class _Flow:
    id: str
    source: str
    target: str
    name: str
    condition: str


@dataclass
class _Container:
    id: str
    name: str
    elem: Element
    default_lane: str | None = None
    nodes: dict[str, Element] = field(default_factory=dict)
    flows: dict[str, _Flow] = field(default_factory=dict)
    out: dict[str, list[_Flow]] = field(default_factory=dict)
    inc: dict[str, list[_Flow]] = field(default_factory=dict)
    artifacts: list[tuple[str, str, str]] = field(default_factory=list)
    unknown: list[tuple[str, str, str]] = field(default_factory=list)
    after_work: bool = False


def _local(elem: Element) -> str:
    tag = elem.tag if isinstance(elem.tag, str) else ""
    if tag.startswith("{"):
        namespace, _, local = tag[1:].partition("}")
        return local if namespace == BPMN_NS else ""
    return ""


def _q(name: str) -> str:
    return f"{{{BPMN_NS}}}{name}"


def _clean(text: str | None, limit: int) -> str:
    cleaned = " ".join(_CONTROL.sub(" ", text or "").replace("$", "＄").split())
    return cleaned[:limit]


def _slug(text: str | None, separator: str = "_") -> str:
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", separator, folded).strip(separator)


def _choice_is(step: str, label: str) -> str:
    return "$" + step + ".output.choice == " + json.dumps(label)


def _bounded_int(text: str | None) -> int | None:
    if text is None:
        return None
    digits = text.strip()
    if not re.fullmatch(r"[0-9]+", digits):
        return None
    significant = digits.lstrip("0") or "0"
    return int(significant) if len(significant) <= 6 else _BIGNUM


_HINT_ATTRIBUTES = frozenset({"assignee", "candidateUsers", "candidateGroups", "candidateStarterUsers", "owner"})
_ROLE_ELEMENTS = frozenset({"potentialOwner", "performer", "humanPerformer", "resourceRole"})


def _depth(value: Any) -> int:
    deepest = 0
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        item, level = stack.pop()
        deepest = max(deepest, level)
        if deepest > MAX_DOCUMENT_DEPTH:
            return deepest
        if isinstance(item, dict):
            stack.extend((v, level + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, level + 1) for v in item)
    return deepest


def _hints(node: Element) -> list[str]:
    found: list[str] = []
    for key, value in node.attrib.items():
        local = key.rsplit("}", 1)[-1]
        if local in _HINT_ATTRIBUTES and value.strip():
            found.append(_clean(f"{local}: {value}", 100))
    for child in node:
        if _local(child) in _ROLE_ELEMENTS:
            text = " ".join("".join(child.itertext()).split())
            if text:
                found.append(_clean(f"{_local(child)}: {text}", 100))
    seen: list[str] = []
    for hint in found:
        if hint not in seen:
            seen.append(hint)
    return seen[:10]


def _lost_content(node: Element, carried_documentation: bool) -> list[str]:
    lost = []
    extension = node.find(_q("extensionElements"))
    if extension is not None and len(extension):
        lost.append("extension elements (modeller or engine settings) are not read")
    if not carried_documentation:
        doc = _clean(_documentation(node), 160)
        if doc:
            lost.append(f"its documentation is not carried over: {doc}")
    return lost


def _documentation(elem: Element) -> str:
    return " ".join(
        "".join(doc.itertext()).strip() for doc in elem.findall(_q("documentation")) if "".join(doc.itertext()).strip()
    )


def _prescan(text: str) -> None:
    total = 0
    tags = 0
    position = 0
    size = len(text)
    while position < size:
        start = text.find("<", position)
        if start < 0:
            return
        for opener, closer in (("<!--", "-->"), ("<![CDATA[", "]]>"), ("<?", "?>")):
            if text.startswith(opener, start):
                end = text.find(closer, start + len(opener))
                position = size if end < 0 else end + len(closer)
                break
        else:
            if text.startswith(("</", "<!"), start):
                end = text.find(">", start)
                position = size if end < 0 else end + 1
                continue
            match = _TAG_END.match(text, start + 1)
            if match is None:
                raise BpmnImportError("not valid XML: an element is never closed")
            position = match.end()
            tags += 1
            if tags > MAX_BPMN_ELEMENTS:
                raise BpmnImportError(f"the BPMN file has more than {MAX_BPMN_ELEMENTS} elements")
            span = match.group(0)[:-1]
            name = re.match(r"[^\s/]*", span)
            if name is not None and len(name.group(0)) > MAX_NAME_CHARS:
                raise BpmnImportError(f"an element name is longer than {MAX_NAME_CHARS} characters")
            count = 0
            offset = len(name.group(0)) if name is not None else 0
            while True:
                attribute = _ATTRIBUTE.match(span, offset)
                if attribute is None:
                    break
                offset = attribute.end()
                count += 1
                attr_name = attribute.group(1)
                value = attribute.group(2) if attribute.group(2) is not None else attribute.group(3)
                if len(attr_name) > MAX_NAME_CHARS:
                    raise BpmnImportError(f"an attribute name is longer than {MAX_NAME_CHARS} characters")
                if (attr_name == "xmlns" or attr_name.startswith("xmlns:")) and len(value) > MAX_NAMESPACE_CHARS:
                    raise BpmnImportError(f"a namespace is longer than {MAX_NAMESPACE_CHARS} characters")
            total += count
            if count > MAX_ATTRIBUTES_PER_ELEMENT or total > MAX_ATTRIBUTES_TOTAL:
                raise BpmnImportError("the BPMN file has too many attributes")


def parse_bpmn_xml(data: str | bytes) -> Element:
    if isinstance(data, str):
        data = re.sub(r"^\s*<\?xml[^>]*\?>", "", data).encode("utf-8")
    if len(data) > MAX_BPMN_BYTES:
        raise BpmnImportError(f"a BPMN file is at most {MAX_BPMN_BYTES // 1024} KB")
    if not data.strip():
        raise BpmnImportError("the BPMN file is empty")
    if b"\x00" in data:
        raise BpmnImportError("only UTF-8 BPMN files are read")
    _prescan(data.decode("utf-8", errors="replace"))
    depth = 0
    count = 0
    root: Element | None = None
    try:
        for event, elem in SafeET.iterparse(
            io.BytesIO(data), events=("start", "end"), forbid_dtd=True, forbid_entities=True, forbid_external=True
        ):
            if event == "start":
                depth += 1
                count += 1
                if depth > MAX_BPMN_DEPTH:
                    raise BpmnImportError(f"the BPMN file nests more than {MAX_BPMN_DEPTH} levels")
                if count > MAX_BPMN_ELEMENTS:
                    raise BpmnImportError(f"the BPMN file has more than {MAX_BPMN_ELEMENTS} elements")
            else:
                depth -= 1
                root = elem
    except DefusedXmlException as exc:
        raise BpmnImportError("the BPMN file uses a DTD, entities or external references, which are refused") from exc
    except ParseError as exc:
        raise BpmnImportError(f"not valid XML: {exc}") from exc
    except (ValueError, LookupError, RecursionError) as exc:
        if isinstance(exc, BpmnImportError):
            raise
        raise BpmnImportError("the BPMN file could not be read") from exc
    if root is None or root.tag != _q("definitions"):
        raise BpmnImportError("not a BPMN 2.0 file: the root element is not bpmn:definitions in the BPMN 2.0 namespace")
    return root


def _build_container(elem: Element, default_lane: str | None) -> _Container:
    container = _Container(elem.get("id") or "process", elem.get("name") or "", elem, default_lane)
    for index, child in enumerate(elem):
        tag = _local(child)
        if not tag:
            continue
        ident = child.get("id") or f"_{tag}_{index}"
        if tag in _FLOW_NODES:
            container.nodes[ident] = child
        elif tag == "sequenceFlow":
            container.flows[ident] = _Flow(
                ident,
                child.get("sourceRef") or "",
                child.get("targetRef") or "",
                _clean(child.get("name"), 120),
                _clean("".join(child.findtext(_q("conditionExpression")) or ""), 300),
            )
        elif tag in _ARTIFACTS:
            container.artifacts.append((ident, tag, child.get("name") or ""))
        elif tag not in _SILENT:
            container.unknown.append((ident, tag, child.get("name") or ""))
    for flow in container.flows.values():
        if flow.source in container.nodes and flow.target in container.nodes:
            container.out.setdefault(flow.source, []).append(flow)
            container.inc.setdefault(flow.target, []).append(flow)
    return container


def _collect_lanes(lane_set: Element, out: dict[str, str]) -> None:
    for lane in lane_set.findall(_q("lane")):
        name = lane.get("name") or lane.get("id") or ""
        child = lane.find(_q("childLaneSet"))
        if child is not None:
            _collect_lanes(child, out)
        for ref in lane.findall(_q("flowNodeRef")):
            if ref.text and ref.text.strip():
                out.setdefault(ref.text.strip(), name)


def _event_definitions(elem: Element) -> list[str]:
    found = []
    for child in elem:
        if (
            isinstance(child.tag, str)
            and child.tag.startswith("{" + BPMN_NS + "}")
            and child.tag.endswith("EventDefinition")
        ):
            found.append(_local(child).removesuffix("EventDefinition"))
    return found


def _timer_text(elem: Element) -> str:
    for definition in elem.findall(_q("timerEventDefinition")):
        for child in definition:
            if _local(child) in ("timeCycle", "timeDate", "timeDuration") and child.text:
                return _clean(child.text, 100)
    return ""


class _Converter:
    def __init__(self, root: Element, process: Element, participant_name: str):
        self.root = root
        self.process = process
        self.participant_name = participant_name
        self.taken: set[str] = set(_RESERVED_NAMES)
        self.bindings: dict[str, dict[str, str]] = {}
        self.binding_info: dict[str, dict[str, Any]] = {}
        self.binding_keys: dict[tuple[str, str | None], str] = {}
        self.entries: dict[str, dict[str, Any]] = {}
        self.extra_entries: list[dict[str, Any]] = []
        self.done: set[str] = set()
        self.cut_back: set[str] = set()
        self.last_stop: str | None = None
        self.end_count = 0
        self.active: set[str] = set()
        self.lane_of: dict[str, str] = {}
        self.lanes: list[tuple[str, str]] = []
        self.containers: list[_Container] = []
        self.notes: list[str] = []
        self.order = {
            elem.get("id"): index for index, elem in enumerate(root.iter()) if isinstance(elem.get("id"), str)
        }

    def unique(self, base: str, limit: int = 32) -> str:
        base = base[:limit] or "step"
        candidate = base
        number = 2
        while candidate in self.taken:
            suffix = f"_{number}"
            candidate = base[: limit - len(suffix)] + suffix
            number += 1
        self.taken.add(candidate)
        return candidate

    def step_name(self, name: str | None, ident: str, fallback: str, use_id: bool = True) -> str:
        base = _slug(name)[:28] or (_slug(ident)[:28] if use_id else "") or fallback
        if not re.match(r"[a-z]", base):
            base = "s_" + base
        return self.unique(base)

    def binding(self, kind: str, lane: str | None, step: str, hints: list[str] | None = None) -> str:
        key = (kind, lane)
        name = self.binding_keys.get(key)
        if name is None:
            base = kind + (f"_{_slug(lane)}" if lane and _slug(lane) else "")
            name = self.unique(base[:32].rstrip("_"))
            self.binding_keys[key] = name
            self.bindings[name] = {kind: PLACEHOLDER[kind]}
            self.binding_info[name] = {
                "name": name,
                "kind": kind,
                "placeholder": PLACEHOLDER[kind],
                "lane": lane,
                "used_by": [],
                "hints": [],
            }
        self.binding_info[name]["used_by"].append(step)
        for hint in hints or []:
            if hint not in self.binding_info[name]["hints"]:
                self.binding_info[name]["hints"].append(hint)
        return name

    def record(
        self,
        ident: str,
        type_: str,
        name: str,
        outcome: str,
        became: str | None = None,
        reason: str | None = None,
        step: str | None = None,
        needs_binding: list[str] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "id": ident,
            "type": type_,
            "name": _clean(name, 200),
            "outcome": outcome,
            "became": became,
            "reason": reason,
            "step": step,
            "needs_binding": needs_binding or [],
        }
        self.entries[ident] = entry
        return entry

    def annotate(self, ident: str, reason: str) -> None:
        entry = self.entries.get(ident)
        if entry is None:
            return
        entry["reason"] = "; ".join(filter(None, [entry["reason"], reason]))
        if entry["outcome"] == "mapped":
            entry["outcome"] = "approximated"

    def discard(self, steps: list[dict[str, Any]], why: str) -> None:
        names = {name for name, _ in iter_steps(steps)}
        for entry in [*self.entries.values(), *self.extra_entries]:
            if entry["step"] in names:
                entry["outcome"] = "not_carried"
                entry["became"] = None
                entry["reason"] = "; ".join(filter(None, [why, entry["reason"]]))
                entry["needs_binding"] = []
        self.release(names)

    def release(self, names: set[str]) -> None:
        for binding in list(self.binding_info):
            info = self.binding_info[binding]
            info["used_by"] = [u for u in info["used_by"] if u not in names]
            if not info["used_by"]:
                del self.binding_info[binding]
                self.bindings.pop(binding, None)
                self.binding_keys = {k: v for k, v in self.binding_keys.items() if v != binding}

    def note_extra(
        self,
        ident: str,
        type_: str,
        name: str,
        outcome: str,
        became: str | None,
        reason: str | None,
        step: str | None = None,
    ):
        self.extra_entries.append(
            {
                "id": ident,
                "type": type_,
                "name": _clean(name, 200),
                "outcome": outcome,
                "became": became,
                "reason": reason,
                "step": step,
                "needs_binding": [],
            }
        )

    def forward(self, ctx: _Container, node_id: str) -> list[_Flow]:
        kept = []
        for flow in ctx.out.get(node_id, []):
            if flow.target in self.active or flow.target == node_id:
                self.cut_back.add(node_id)
                self.annotate(
                    node_id,
                    f"the flow {flow.id!r} back to {flow.target!r} is not carried, so any decision that chose "
                    "between repeating and going on is lost; the steps run once and go on",
                )
                self.record(
                    flow.id,
                    "sequenceFlow",
                    flow.name,
                    "not_carried",
                    reason=(
                        f"a flow back to {flow.target!r} makes a loop with no known bound; the steps run once. "
                        f"To repeat them, wrap them in a 'for' step with max_iterations (at most {MAX_LOOP_ITERATIONS})"
                    ),
                )
            else:
                kept.append(flow)
        return kept

    def reachable(self, ctx: _Container, start: str, stop: set[str]) -> list[str]:
        order: list[str] = []
        seen = {start}
        queue = deque([start])
        while queue:
            current = queue.popleft()
            order.append(current)
            if current in stop and current != start:
                continue
            for flow in ctx.out.get(current, []):
                target = flow.target
                if target in seen or target in self.active or target in self.done:
                    continue
                seen.add(target)
                queue.append(target)
        return order

    def join_note(self, ctx: _Container, exclusive: bool, join: str | None, targets: int) -> str | None:
        if join is None or targets < 2:
            return None
        join_tag = _local(ctx.nodes[join])
        name = ctx.nodes[join].get("name") or join
        if not exclusive:
            if join_tag in ("parallelGateway", "endEvent"):
                return None
            return (
                f"the branches meet at '{name}', which is not a parallel join: BPMN would run what follows once per "
                "branch, the draft waits for all branches and runs it once"
            )
        if join_tag == "parallelGateway":
            return (
                f"the paths meet at the parallel join '{name}', which would wait for paths that were not taken; "
                "the draft continues after whichever path was taken"
            )
        return None

    def end_guard(self, ctx: _Container, where: str) -> None:
        if ctx.after_work:
            raise BpmnImportError(
                f"'{where}' inside the sub-process '{ctx.name or ctx.id}' needs a path that ends the process, but the "
                "language can only end the whole workflow, which would skip the work after the sub-process; "
                "restructure the diagram so the sub-process has no early end, or move the choice outside it"
            )

    def has_work(self, ctx: _Container, node_id: str) -> bool:
        return any(
            _local(ctx.nodes[n]) in _TASKS and n not in self.done and n not in self.active
            for n in self.reachable(ctx, node_id, set())
        )

    def find_join(self, ctx: _Container, starts: list[str], stop: set[str]) -> str | None:
        reach = [self.reachable(ctx, start, stop) for start in starts]
        sets = [set(r) for r in reach]
        for node in reach[0]:
            if all(node in s for s in sets):
                return node
        return None

    def walk(self, ctx: _Container, start: str, stop: set[str]) -> tuple[list[dict[str, Any]], str]:
        steps: list[dict[str, Any]] = []
        added: list[str] = []
        halt = "end"
        cur = start
        while True:
            if cur in stop:
                halt = "stop"
                self.last_stop = cur
                break
            if cur in self.done or cur in self.active:
                self.record(
                    cur,
                    _local(ctx.nodes[cur]),
                    ctx.nodes[cur].get("name") or "",
                    "not_carried",
                    reason="reached again by a second path that does not join at a gateway; it is carried once",
                )
                halt = "cut"
                break
            node = ctx.nodes[cur]
            tag = _local(node)
            self.active.add(cur)
            added.append(cur)
            if tag == "endEvent":
                self.end_event(node)
                halt = "end"
                break
            steps += self.emit(ctx, node, tag)
            flows = self.forward(ctx, cur)
            if not flows:
                halt = "end"
                break
            if len(flows) == 1:
                flow = flows[0]
                if flow.condition and cur not in self.cut_back and tag != "parallelGateway":
                    inner, halt = self.walk(ctx, flow.target, stop)
                    steps += self.guard_flow(ctx, node, flow, inner, halt)
                    break
                cur = flow.target
                continue
            items, join = self.split(ctx, node, tag, flows, stop)
            steps += items
            if join is None:
                halt = "end"
                break
            cur = join
        self.active -= set(added)
        self.done |= set(added)
        return steps, halt

    def guard_flow(
        self, ctx: _Container, node: Element, flow: _Flow, inner: list[dict[str, Any]], halt: str
    ) -> list[dict[str, Any]]:
        ident = node.get("id") or ""
        if not inner and halt != "stop":
            why = f"the condition {flow.condition!r} is dropped because no step follows it"
            self.note_extra(flow.id, "sequenceFlow", flow.name, "not_carried", None, why)
            self.annotate(ident, why)
            return []
        self.end_guard(ctx, node.get("name") or ident)
        label = _slug(flow.name)[:40] or "pass"
        if label in _TYPE_TOKENS or label == "otherwise":
            label += "_"
        title = flow.name or node.get("name") or ""
        decide = self.step_name(f"decide {title}", flow.id, "decide", use_id=False)
        switch = self.step_name(f"switch {title}", flow.id, "switch", use_id=False)
        binding = self.binding("agent", self.lane_for(ctx, ident), decide)
        task = _clean(
            f"Decide whether the process goes on after '{node.get('name') or ident}'. "
            f"Choose '{label}' if this holds, otherwise 'otherwise': {flow.condition}",
            3900,
        )
        case: dict[str, Any] = {"when": _choice_is(decide, label)}
        reason = (
            "the condition is copied into the agent's task text, not evaluated; when no case matches the workflow ends"
        )
        if inner:
            case["do"] = inner
            cases: list[dict[str, Any]] = [case]
            self.end_count += 1
        else:
            pad = self.unique(f"pass_{label}"[:32])
            self.binding_info[binding]["used_by"].append(pad)
            case["do"] = [
                {
                    pad: {
                        "agent": f"$bindings.{binding}",
                        "task": "The condition held; confirm and continue.",
                        "output_schema": dict(AGENT_OUTPUT),
                    }
                }
            ]
            cases = [case, {"default": "end"}]
            self.end_count += 1
            reason = (
                "the flow leads straight to a point where paths meet; the condition is carried as a choice at the end "
                "of this path, and when it does not hold the workflow ends so the work after the join does not run. "
                "The condition is copied into the agent's task text, not evaluated"
            )
        self.note_extra(
            flow.id,
            "sequenceFlow",
            flow.name,
            "approximated",
            f"a deciding agent step {decide!r} and a switch {switch!r}",
            reason,
            step=decide,
        )
        self.annotate(ident, f"the condition on the flow {flow.id!r} is carried as a switch")
        return [
            {
                decide: {
                    "agent": f"$bindings.{binding}",
                    "task": task,
                    "output_schema": {"choice": [label, "otherwise"]},
                }
            },
            {switch: {"switch": cases}},
        ]

    def end_event(self, node: Element) -> None:
        ident = node.get("id") or ""
        kinds = _event_definitions(node)
        if kinds:
            self.record(
                ident,
                "endEvent",
                node.get("name") or "",
                "approximated",
                became="the workflow ends here",
                reason=f"the end event's {', '.join(kinds)} behaviour is not carried over",
            )
        else:
            self.record(ident, "endEvent", node.get("name") or "", "mapped", became="the workflow ends here")

    def emit(self, ctx: _Container, node: Element, tag: str) -> list[dict[str, Any]]:
        ident = node.get("id") or ""
        name = node.get("name") or ""
        if tag == "startEvent":
            kinds = _event_definitions(node)
            if kinds:
                timer = _timer_text(node)
                detail = f" ({timer})" if timer else ""
                self.record(
                    ident,
                    tag,
                    name,
                    "not_carried",
                    reason=(
                        f"a {', '.join(kinds)} start{detail} is not carried over; the draft starts manually. "
                        "Set a trigger if the process should run on a schedule"
                    ),
                )
            else:
                became = "the trigger: manual start" if ctx.elem is self.process else "start of the group"
                self.record(ident, tag, name, "mapped", became=became)
            return []
        if tag in ("intermediateCatchEvent", "intermediateThrowEvent"):
            kind_text = ", ".join(_event_definitions(node)) or "none-type"
            self.record(
                ident,
                tag,
                name,
                "not_carried",
                reason=f"a {kind_text} event is not supported (timers, messages, signals and links are not carried); the flow continues past it",
            )
            return []
        if tag in _GATEWAYS:
            self.record(ident, tag, name, "mapped", became="no step of its own: the paths join here")
            return []
        if tag in _SUBPROCESSES:
            return self.emit_subprocess(ctx, node, tag)
        if tag == "callActivity":
            self.record(
                ident,
                tag,
                name,
                "not_carried",
                reason=(
                    f"a call activity to {node.get('calledElement') or 'another process'} needs an existing workflow "
                    "pinned by its digest; add a workflow step for it by hand"
                ),
            )
            return []
        if tag == "receiveTask":
            self.record(
                ident,
                tag,
                name,
                "not_carried",
                reason="waiting for a message is not supported; the flow continues past it",
            )
            return []
        return self.emit_task(ctx, node, tag)

    def lane_for(self, ctx: _Container, ident: str) -> str | None:
        return self.lane_of.get(ident) or ctx.default_lane

    def task_text(self, node: Element, extra: str = "") -> str:
        parts = [_clean(node.get("name"), 200), _clean(_documentation(node), 1500), extra]
        return " - ".join(p for p in parts if p)[:3900]

    def emit_task(self, ctx: _Container, node: Element, tag: str) -> list[dict[str, Any]]:
        ident = node.get("id") or ""
        name = node.get("name") or ""
        step = self.step_name(name, ident, "step")
        lane = self.lane_for(ctx, ident)
        hints = _hints(node)
        if tag in _AUTOMATED_TASKS:
            binding = self.binding("agent", lane, step, hints)
            extra = "The BPMN script body is not carried over." if tag == "scriptTask" else ""
            body: dict[str, Any] = {
                "agent": f"$bindings.{binding}",
                "task": self.task_text(node, extra) or step,
                "output_schema": dict(AGENT_OUTPUT),
            }
            reason: str | None
            became = f"agent step {step!r} (placeholder; the designer chooses an agent or replaces it with a call)"
            reason = {
                "serviceTask": "service tasks name no Agnes action; choose an agent, or a call step with a contract",
                "scriptTask": "the script body is not carried over; describe the work in the task text",
                "sendTask": "sending is outside the draft; choose a call step with a contract or keep the agent",
                "businessRuleTask": "the rule is not carried over; describe it in the task text",
            }[tag]
            if hints:
                reason = f"{reason}; assignee hints, not applied: {', '.join(hints)}"
            self.record(ident, tag, name, "approximated", became, reason, step, [binding])
        else:
            binding = self.binding("person", lane, step, hints)
            body = {"human": f"$bindings.{binding}"}
            text = self.task_text(node)
            if text:
                body["task"] = text
            became = f"human step {step!r}"
            reason = "a generic task has no type; it became a human step" if tag == "task" else None
            if hints:
                reason = "; ".join(filter(None, [reason, "assignee hints, not applied: " + ", ".join(hints)]))
            self.record(ident, tag, name, "mapped", became, reason, step, [binding])
        return self.apply_loop(node, ident, name, step, body)

    def apply_loop(self, node: Element, ident: str, name: str, step: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        entry = self.entries[ident]
        standard = node.find(_q("standardLoopCharacteristics"))
        multi = node.find(_q("multiInstanceLoopCharacteristics"))
        if standard is None and multi is None:
            return [{step: body}]
        bound: int | None = None
        what = "a standard loop"
        if standard is not None:
            bound = _bounded_int(standard.get("loopMaximum"))
        else:
            what = "a multi-instance task"
            cardinality = multi.findtext(_q("loopCardinality")) if multi is not None else None
            bound = _bounded_int(cardinality)
        if bound is None or bound < 1:
            entry["outcome"] = "approximated"
            entry["reason"] = (
                (entry["reason"] + "; " if entry["reason"] else "")
                + f"{what} has no fixed maximum, so the step runs once. To repeat it, wrap it in a 'for' step "
                f"with max_iterations (at most {MAX_LOOP_ITERATIONS})"
            )
            return [{step: body}]
        capped = min(bound, MAX_LOOP_ITERATIONS)
        outer = self.unique(("repeat_" + step)[:32])
        entry["outcome"] = "approximated"
        entry["became"] = f"{entry['became']}, repeated up to {capped} times by loop step {outer!r}"
        entry["reason"] = (
            (entry["reason"] + "; " if entry["reason"] else "")
            + f"{what} with maximum {'over 999999' if bound >= _BIGNUM else bound}"
            + (f" (capped at {MAX_LOOP_ITERATIONS})" if bound > MAX_LOOP_ITERATIONS else "")
            + ": the loop condition is not carried over, so the loop runs the maximum; replace 'while: true' with a condition"
        )
        return [{outer: {"for": {"max_iterations": capped, "while": True, "do": [{step: body}]}}}]

    def emit_subprocess(self, ctx: _Container, node: Element, tag: str) -> list[dict[str, Any]]:
        ident = node.get("id") or ""
        name = node.get("name") or ""
        if node.get("triggeredByEvent") == "true":
            self.record(
                ident, tag, name, "not_carried", reason="an event sub-process runs on an event, which is not supported"
            )
            return []
        sub = _build_container(node, self.lane_for(ctx, ident))
        sub.after_work = ctx.after_work or any(self.has_work(ctx, f.target) for f in ctx.out.get(ident, []))
        self.containers.append(sub)
        step = self.step_name(name, ident, "group")
        inner = self.convert_container(sub)
        if not inner:
            self.record(ident, tag, name, "not_carried", reason="the sub-process holds nothing the workflow can carry")
            return []
        self.record(
            ident,
            tag,
            name,
            "mapped" if tag == "subProcess" else "approximated",
            became=f"a group of steps {step!r} (inline sequence)",
            reason=None if tag == "subProcess" else f"a {tag} is carried as a plain sequence",
            step=step,
        )
        return self.apply_loop(node, ident, name, step, {"do": inner})

    def split(
        self, ctx: _Container, node: Element, tag: str, flows: list[_Flow], stop: set[str]
    ) -> tuple[list[dict[str, Any]], str | None]:
        ident = node.get("id") or ""
        name = node.get("name") or ""
        exclusive = tag in _EXCLUSIVE_LIKE or any(f.condition for f in flows) or bool(node.get("default"))
        if tag == "parallelGateway" or not exclusive:
            return self.build_fork(ctx, tag, ident, name, flows, stop)
        return self.build_switch(ctx, node, tag, ident, name, flows, stop)

    def build_fork(
        self,
        ctx: _Container,
        tag: str,
        ident: str,
        name: str,
        flows: list[_Flow],
        stop: set[str],
    ) -> tuple[list[dict[str, Any]], str | None]:
        dropped = flows[MAX_FORK_BRANCHES:]
        targets = [f.target for f in flows[:MAX_FORK_BRANCHES]]
        for flow in dropped:
            self.note_extra(
                flow.id,
                "sequenceFlow",
                flow.name,
                "not_carried",
                None,
                f"a fork holds at most {MAX_FORK_BRANCHES} branches; this branch is not carried over",
            )
        join = self.find_join(ctx, targets, stop)
        branch_stop = stop | ({join} if join else set())
        fork_name = self.step_name(name, ident, "parallel", use_id=False)
        results = []
        stops: list[str | None] = []
        note = self.join_note(ctx, False, join, len(targets))
        ends_before = self.end_count
        ended = False
        for target in targets:
            branch_label = self.unique(f"branch_{_slug(ctx.nodes[target].get('name'))}"[:32].rstrip("_"))
            steps, branch_halt = self.walk(ctx, target, branch_stop)
            results.append((branch_label, steps))
            if branch_halt == "stop":
                stops.append(self.last_stop)
            elif branch_halt == "end":
                ended = True
        if join is None and stops:
            join = stops[0]
        if join is not None and (ended or self.end_count > ends_before) and self.has_work(ctx, join):
            raise BpmnImportError(
                f"a path inside the parallel branches of '{name or ident}' ends the process while the other branches "
                "join and work follows the join; the language waits for every branch, so that work would run after "
                "the process was meant to end; restructure the diagram so the ending path is outside the parallel part"
            )
        branches = {label: {"do": steps} for label, steps in results if steps}
        became = f"parallel branches {fork_name!r}, joined when all finish"
        reasons = []
        if note:
            reasons.append(note)
        if tag != "parallelGateway":
            reasons.append("several flows leave this element without conditions, so they run in parallel")
        if dropped:
            reasons.append(f"{len(dropped)} branch(es) beyond {MAX_FORK_BRANCHES} are not carried over")
        empty = len(results) - len(branches)
        if empty:
            reasons.append(f"{empty} branch(es) with no steps are dropped")
        if len(branches) < 2:
            items = [item for _label, steps in results for item in steps]
            became = "no fork: fewer than two branches hold steps, so they run in sequence"
            result: list[dict[str, Any]] = items
        else:
            result = [{fork_name: {"fork": branches}}]
        entry = self.entries[ident]
        entry["became"] = became
        entry["reason"] = "; ".join(filter(None, [entry["reason"], *reasons])) or None
        if tag in _GATEWAYS:
            entry["step"] = fork_name
        if reasons and entry["outcome"] == "mapped":
            entry["outcome"] = "approximated"
        return result, join

    def build_switch(
        self,
        ctx: _Container,
        node: Element,
        tag: str,
        ident: str,
        name: str,
        flows: list[_Flow],
        stop: set[str],
    ) -> tuple[list[dict[str, Any]], str | None]:
        dropped = flows[MAX_SWITCH_CASES:]
        flows = flows[:MAX_SWITCH_CASES]
        for flow in dropped:
            self.note_extra(
                flow.id,
                "sequenceFlow",
                flow.name,
                "not_carried",
                None,
                f"a choice holds at most {MAX_SWITCH_CASES} paths; this path is not carried over",
            )
        join = self.find_join(ctx, [f.target for f in flows], stop)
        branch_stop = stop | ({join} if join else set())
        decide = self.step_name(f"decide {name}" if name else "", ident, "decide", use_id=False)
        switch = self.step_name(f"switch {name}" if name else "", ident, "switch", use_id=False)
        lane = self.lane_for(ctx, ident)
        agent_binding = self.binding("agent", lane, decide)
        default_id = node.get("default")
        labels: list[str] = []
        walked: list[tuple[_Flow, str, list[dict[str, Any]], str]] = []
        stops: list[str | None] = []
        for flow in flows:
            label = _slug(flow.name) or _slug(ctx.nodes[flow.target].get("name")) or _slug(flow.id) or "path"
            label = label[:40]
            if label in _TYPE_TOKENS:
                label += "_"
            base = label
            number = 2
            while label in labels:
                label = f"{base}_{number}"
                number += 1
            labels.append(label)
            steps, halt = self.walk(ctx, flow.target, branch_stop)
            walked.append((flow, label, steps, halt))
            if halt == "stop":
                stops.append(self.last_stop)
        if join is None and stops:
            join = stops[0]
        cases: list[dict[str, Any]] = []
        default: Any = None
        reasons = []
        merge_note = self.join_note(ctx, True, join, len(flows))
        if merge_note:
            reasons.append(merge_note)
        end_only: list[_Flow] = []
        after = ([join] if join is not None else []) + [n for n in stops if n]
        continues = any(self.has_work(ctx, n) for n in after)
        default_label: str | None = None
        ends = False
        other_default = default_id is not None and any(w[0].id == default_id for w in walked)
        for flow, label, steps, halt in walked:
            is_default = flow.id == default_id
            if steps and halt == "end" and continues:
                lost = len(list(iter_steps(steps)))
                if is_default:
                    ends = True
                    default = "end"
                    self.discard(steps, "its path ends the process and a case cannot end it after steps")
                    reasons.append(
                        f"the default path '{label}' ends the process after {lost} step(s); only 'end' can end it, so those steps are not carried"
                    )
                elif not other_default and default is None:
                    ends = True
                    self.discard(steps, "its path ends the process and a case cannot end it after steps")
                    reasons.append(
                        f"the path '{label}' ends the process after {lost} step(s); it is left out of the switch (no case matching ends the workflow) and those steps are not carried"
                    )
                else:
                    raise BpmnImportError(
                        f"the path '{label}' at '{name or ident}' ends the process after {lost} step(s) while another "
                        "path goes on, and the language cannot end a workflow after steps inside a case; "
                        "restructure the diagram so the ending path is the default, or ends directly"
                    )
                continue
            if not steps and halt != "stop":
                if is_default:
                    ends = True
                    default = "end"
                else:
                    end_only.append(flow)
                continue
            if not steps:
                pad = self.unique(f"pass_{label}"[:32])
                steps = [
                    {
                        pad: {
                            "agent": f"$bindings.{agent_binding}",
                            "task": f"Nothing to do on the path '{label}'; confirm and continue.",
                            "output_schema": dict(AGENT_OUTPUT),
                        }
                    }
                ]
                self.binding_info[agent_binding]["used_by"].append(pad)
                reasons.append(
                    f"the empty path '{label}' got a placeholder step because a case needs at least one step"
                )
            if is_default:
                default = steps
                default_label = label
            else:
                cases.append({"when": _choice_is(decide, label), "do": steps})
        for flow in end_only:
            if default is None:
                ends = True
                default = "end"
            elif isinstance(default, list) and default_label is not None:
                cases.append({"when": _choice_is(decide, default_label), "do": default})
                ends = True
                default = "end"
                reasons.append(
                    f"the default path '{default_label}' became an explicit case so that the path ending the process "
                    "directly can be the default, which ends the workflow"
                )
        if dropped:
            reasons.append(f"{len(dropped)} path(s) beyond {MAX_SWITCH_CASES} are not carried over")
        option_lines = []
        for flow, label, _steps, _halt in walked:
            detail = flow.condition or flow.name or ""
            default_note = " (default)" if flow.id == default_id else ""
            option_lines.append(f"'{label}'{default_note}: {detail}" if detail else f"'{label}'{default_note}")
        task = _clean(
            f"Decide which path the process takes at '{name or ident}'. Options - " + "; ".join(option_lines), 3900
        )
        if cases and ends:
            self.end_guard(ctx, name or ident)
            self.end_count += 1
        items: list[dict[str, Any]] = []
        if not cases:
            if isinstance(default, list):
                items = default
            became = "no switch: only one path holds steps"
            self.release({decide})
            reasons.append(
                "the choice between the paths is not carried: "
                + ("only one path holds steps" if isinstance(default, list) else "every path ends the process directly")
            )
        else:
            decide_body = {
                "agent": f"$bindings.{agent_binding}",
                "task": task,
                "output_schema": {"choice": list(labels)},
            }
            cases_out = cases + ([{"default": default}] if default is not None else [])
            items = [{decide: decide_body}, {switch: {"switch": cases_out}}]
            became = f"agent step {decide!r} that picks the path, then switch {switch!r}"
        outcome = "mapped" if tag == "exclusiveGateway" and cases else "approximated"
        if tag == "inclusiveGateway":
            reasons.insert(0, "an inclusive gateway can take several paths at once; the draft takes exactly one")
        elif tag in ("eventBasedGateway", "complexGateway"):
            reasons.insert(0, f"a {tag} is not supported; it is carried as an exclusive choice")
        if any(f.condition for f in flows):
            reasons.append("the conditions are copied into the deciding agent's task text, not evaluated")
        if reasons and outcome == "mapped":
            outcome = "approximated"
        self.record(
            ident, tag, name, outcome, became, "; ".join(reasons) or None, switch, [agent_binding] if cases else []
        )
        for flow, label, _steps, _halt in walked:
            self.note_extra(
                flow.id,
                "sequenceFlow",
                flow.name,
                "mapped" if cases else "approximated",
                f"path '{label}'" + (" (default)" if flow.id == default_id else ""),
                None if cases else "the choice between the paths is not carried",
                step=switch if cases else None,
            )
        return items, join

    def convert_container(self, ctx: _Container) -> list[dict[str, Any]]:
        starts = [i for i, n in ctx.nodes.items() if _local(n) == "startEvent"]
        if not starts:
            starts = [
                i
                for i, n in ctx.nodes.items()
                if not ctx.inc.get(i) and _local(n) != "boundaryEvent" and not n.get("triggeredByEvent")
            ]
        if not starts:
            return []
        if len(starts) == 1:
            steps, _halt = self.walk(ctx, starts[0], set())
            return steps
        return self.build_fork_from_starts(ctx, starts)

    def build_fork_from_starts(self, ctx: _Container, starts: list[str]) -> list[dict[str, Any]]:
        for start in starts:
            self.active.add(start)
        items: list[dict[str, Any]] = []
        join = self.find_join(ctx, starts, set())
        branch_stop = {join} if join else set()
        for start in starts:
            self.active.discard(start)
        fork_name = self.unique("parallel")
        branches: dict[str, Any] = {}
        for start in starts[:MAX_FORK_BRANCHES]:
            label = self.step_name(ctx.nodes[start].get("name"), start, "start")
            steps, _halt = self.walk(ctx, start, branch_stop)
            if steps:
                branches[label] = {"do": steps}
        self.notes.append("several start events were carried as parallel branches")
        if len(branches) >= 2:
            items.append({fork_name: {"fork": branches}})
        else:
            items += [item for body in branches.values() for item in body["do"]]
        if join:
            steps, _halt = self.walk(ctx, join, set())
            items += steps
        return items


def _pick_process(root: Element, process_id: str | None) -> tuple[Element, str, list[Element]]:
    processes = [e for e in root if _local(e) == "process"]
    if not processes:
        raise BpmnImportError("the BPMN file holds no process")
    participants: dict[str, str] = {}
    for collaboration in (e for e in root if _local(e) == "collaboration"):
        for participant in collaboration.findall(_q("participant")):
            ref = participant.get("processRef")
            if ref:
                participants[ref] = participant.get("name") or ""
    if process_id is not None:
        chosen = [p for p in processes if p.get("id") == process_id]
        if not chosen:
            raise BpmnImportError(f"the file has no process with id {process_id!r}")
        process = chosen[0]
    else:
        executable = [p for p in processes if p.get("isExecutable") != "false"]
        process = (executable or processes)[0]
    return process, participants.get(process.get("id") or "", ""), [p for p in processes if p is not process]


def convert_bpmn(data: str | bytes, process_id: str | None = None) -> BpmnImport:
    root = parse_bpmn_xml(data)
    process, participant_name, others = _pick_process(root, process_id)
    converter = _Converter(root, process, participant_name)
    try:
        return _convert(converter, root, process, participant_name, others)
    except RecursionError as exc:
        raise BpmnImportError("the process is too deeply branched to convert") from exc


def _convert(
    converter: _Converter, root: Element, process: Element, participant_name: str, others: list[Element]
) -> BpmnImport:
    lane_ids: list[tuple[str, str, str]] = []
    for lane_set in process.findall(_q("laneSet")):
        _collect_lanes(lane_set, converter.lane_of)
        for lane in lane_set.iter(_q("lane")):
            lane_ids.append((lane.get("id") or "", lane.get("name") or "", lane.get("id") or ""))
    container = _build_container(process, None)
    converter.containers.append(container)
    steps = converter.convert_container(container)
    if not steps:
        raise BpmnImportError("the process holds no task or sub-process the workflow can carry; nothing was converted")
    process_name = _clean(process.get("name") or participant_name, 200)
    process_ident = process.get("id") or "process"
    workflow_name = (_slug(process_name or process_ident, "-") or "bpmn-import")[:63].strip("-") or "bpmn-import"
    if not re.match(r"[a-z0-9]", workflow_name):
        workflow_name = "bpmn-" + workflow_name
    description = _clean(_documentation(process), 2000)
    draft: dict[str, Any] = {
        "dsl": 1,
        "workflow": workflow_name,
        "goal": process_name or f"Imported from the BPMN process {_clean(process_ident, 100)}",
        "trigger": {"manual": True},
        "bindings": converter.bindings,
        "do": steps,
    }
    if description:
        draft["description"] = description
    if _depth(draft) > MAX_DOCUMENT_DEPTH:
        raise BpmnImportError("the process is too deeply branched to convert")

    _sweep(converter, process, root)
    for lane_ident, lane_name, _ in lane_ids:
        used = [info["name"] for info in converter.binding_info.values() if info["lane"] == lane_name]
        converter.record(
            lane_ident or lane_name,
            "lane",
            lane_name,
            "mapped" if used else "ignored",
            became=("binding proposals: " + ", ".join(used)) if used else None,
            reason=None if used else "no carried step sits in this lane",
        )
    for other in others:
        converter.record(
            other.get("id") or "",
            "process",
            other.get("name") or "",
            "not_carried",
            reason="only one process is converted at a time; import it again with its process id",
        )

    flow_total = sum(1 for elem in process.iter(_q("sequenceFlow")))
    if flow_total:
        converter.notes.append(
            f"{flow_total} sequence flows in total: plain ones only order the steps and are not listed; "
            "flows that carry a condition, loop back or leave a dropped element are listed above"
        )
    entries = list(converter.entries.values()) + converter.extra_entries
    entries.sort(key=lambda e: converter.order.get(e["id"], 10**9))
    counts: dict[str, int] = {"mapped": 0, "approximated": 0, "not_carried": 0, "ignored": 0}
    for entry in entries:
        counts[entry["outcome"]] = counts.get(entry["outcome"], 0) + 1
    report = {
        "process": {"id": process_ident, "name": process_name},
        "summary": counts,
        "elements": entries,
        "bindings_to_fill": list(converter.binding_info.values()),
        "notes": converter.notes
        + (
            ["every binding holds the placeholder 'unassigned'; the owner must set a real person or agent"]
            if converter.bindings
            else []
        ),
    }
    return BpmnImport(draft=draft, report=report)


_DEFINITION_LEVEL = {
    "collaboration": "pools and message flows between them are not carried over; only the chosen process is converted",
    "message": "a message definition is not carried over",
    "signal": "a signal definition is not carried over",
    "error": "an error definition is not carried over",
    "escalation": "an escalation definition is not carried over",
    "itemDefinition": "a data type definition is not carried over",
    "resource": "a resource definition is not carried over",
    "dataStore": "a data store is not carried over",
    "category": "categories are not carried over",
    "interface": "a service interface is not carried over",
    "partnerEntity": "a partner definition is not carried over",
    "partnerRole": "a partner definition is not carried over",
}


def _sweep(converter: _Converter, process: Element, root: Element) -> None:
    reported = set(converter.entries) | {e["id"] for e in converter.extra_entries}
    nodes: dict[str, Element] = {
        elem.get("id") or "": elem for elem in process.iter() if _local(elem) in _FLOW_NODES and elem.get("id")
    }
    targets_of: dict[str, list[str]] = {}
    for elem in process.iter(_q("sequenceFlow")):
        targets_of.setdefault(elem.get("sourceRef") or "", []).append(elem.get("targetRef") or "")
    index = 0
    for elem in process.iter():
        tag = _local(elem)
        if elem is process or not tag:
            continue
        index += 1
        ident = elem.get("id") or f"_{tag}_{index}"
        if ident in reported:
            continue
        name = elem.get("name") or ""
        if tag == "boundaryEvent":
            kinds = ", ".join(_event_definitions(elem)) or "plain"
            leaving = [_clean(nodes[t].get("name") or t, 60) if t in nodes else t for t in targets_of.get(ident, [])]
            where = f" and the path leaving it (to {', '.join(repr(x) for x in leaving)}) is dropped" if leaving else ""
            converter.record(
                ident,
                tag,
                name,
                "not_carried",
                reason=(
                    f"a {kinds} boundary event on {elem.get('attachedToRef')!r} is not supported; "
                    f"the task runs without it{where}"
                ),
            )
        elif tag in _SUBPROCESSES and elem.get("triggeredByEvent") == "true":
            converter.record(
                ident, tag, name, "not_carried", reason="an event sub-process runs on an event, which is not supported"
            )
        elif tag == "startEvent" and ident in converter.done:
            continue
        elif tag in _FLOW_NODES:
            converter.record(
                ident,
                tag,
                name,
                "not_carried",
                reason="not reachable from a start event along a carried path (this includes the contents of a sub-process that was not reached)",
            )
        elif tag in _ARTIFACTS:
            converter.record(ident, tag, name, "ignored", reason="documentation or data, not process logic")
        elif tag == "sequenceFlow":
            source, target = elem.get("sourceRef") or "", elem.get("targetRef") or ""
            if source not in nodes or target not in nodes:
                converter.record(
                    ident, tag, name, "ignored", reason="connects to an element outside the converted process"
                )
    for container in converter.containers:
        for ident, tag, name in container.unknown:
            if ident not in converter.entries:
                converter.record(ident, tag, name, "ignored", reason="an element type the importer does not read")
    for child in root:
        tag = _local(child)
        if not tag or tag == "process":
            continue
        reason = _DEFINITION_LEVEL.get(tag, "an element type the importer does not read")
        ident = child.get("id") or f"_{tag}"
        converter.record(ident, tag, child.get("name") or "", "ignored", reason=reason)
        if tag == "collaboration":
            for part in child:
                part_tag = _local(part)
                if part_tag in ("participant", "messageFlow"):
                    converter.record(
                        part.get("id") or f"_{part_tag}",
                        part_tag,
                        part.get("name") or "",
                        "ignored",
                        reason=(
                            "a participant (pool) is not carried over; its name only titles the goal"
                            if part_tag == "participant"
                            else "a message flow between pools is not carried over"
                        ),
                    )
    for container in converter.containers:
        for ident, node in container.nodes.items():
            entry = converter.entries.get(ident)
            if entry is None:
                continue
            tag = _local(node)
            carried_doc = tag in _HUMAN_TASKS or tag in _AUTOMATED_TASKS
            lost = _lost_content(node, carried_doc)
            if lost:
                converter.annotate(ident, "; ".join(lost))
