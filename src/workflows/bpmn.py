from __future__ import annotations

import io
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as SafeET  # type: ignore[import-untyped]
from defusedxml.common import DefusedXmlException  # type: ignore[import-untyped]

from src.workflows.dsl import MAX_FORK_BRANCHES, MAX_LOOP_ITERATIONS, MAX_SWITCH_CASES

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
MAX_BPMN_BYTES = 1024 * 1024
MAX_BPMN_ELEMENTS = 5000
MAX_BPMN_DEPTH = 40

PLACEHOLDER = {"person": "unassigned", "agent": "unassigned"}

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


def _documentation(elem: Element) -> str:
    return " ".join(
        "".join(doc.itertext()).strip() for doc in elem.findall(_q("documentation")) if "".join(doc.itertext()).strip()
    )


def parse_bpmn_xml(data: str | bytes) -> Element:
    if isinstance(data, str):
        data = re.sub(r"^\s*<\?xml[^>]*\?>", "", data).encode("utf-8")
    if len(data) > MAX_BPMN_BYTES:
        raise BpmnImportError(f"a BPMN file is at most {MAX_BPMN_BYTES // 1024} KB")
    if not data.strip():
        raise BpmnImportError("the BPMN file is empty")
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

    def binding(self, kind: str, lane: str | None, step: str) -> str:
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
            }
        self.binding_info[name]["used_by"].append(step)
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

    def note_extra(self, ident: str, type_: str, name: str, outcome: str, became: str | None, reason: str | None):
        self.extra_entries.append(
            {
                "id": ident,
                "type": type_,
                "name": _clean(name, 200),
                "outcome": outcome,
                "became": became,
                "reason": reason,
                "step": None,
                "needs_binding": [],
            }
        )

    def forward(self, ctx: _Container, node_id: str) -> list[_Flow]:
        kept = []
        for flow in ctx.out.get(node_id, []):
            if flow.target in self.active or flow.target == node_id:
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
                cur = flows[0].target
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
        if tag in _AUTOMATED_TASKS:
            binding = self.binding("agent", lane, step)
            extra = "The BPMN script body is not carried over." if tag == "scriptTask" else ""
            body: dict[str, Any] = {"agent": f"$bindings.{binding}", "task": self.task_text(node, extra) or step}
            reason: str | None
            became = f"agent step {step!r} (placeholder; the designer chooses an agent or replaces it with a call)"
            reason = {
                "serviceTask": "service tasks name no Agnes action; choose an agent, or a call step with a contract",
                "scriptTask": "the script body is not carried over; describe the work in the task text",
                "sendTask": "sending is outside the draft; choose a call step with a contract or keep the agent",
                "businessRuleTask": "the rule is not carried over; describe it in the task text",
            }[tag]
            self.record(ident, tag, name, "approximated", became, reason, step, [binding])
        else:
            binding = self.binding("person", lane, step)
            body = {"human": f"$bindings.{binding}"}
            text = self.task_text(node)
            if text:
                body["task"] = text
            became = f"human step {step!r}"
            reason = "a generic task has no type; it became a human step" if tag == "task" else None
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
            maximum = standard.get("loopMaximum")
            if maximum and maximum.strip().isdigit():
                bound = int(maximum)
        else:
            what = "a multi-instance task"
            cardinality = multi.findtext(_q("loopCardinality")) if multi is not None else None
            if cardinality and cardinality.strip().isdigit():
                bound = int(cardinality)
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
            + f"{what} with maximum {bound}"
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
            return self.build_fork(ctx, tag, ident, name, [f.target for f in flows], stop)
        return self.build_switch(ctx, node, tag, ident, name, flows, stop)

    def build_fork(
        self,
        ctx: _Container,
        tag: str,
        ident: str,
        name: str,
        targets: list[str],
        stop: set[str],
    ) -> tuple[list[dict[str, Any]], str | None]:
        dropped = targets[MAX_FORK_BRANCHES:]
        targets = targets[:MAX_FORK_BRANCHES]
        join = self.find_join(ctx, targets, stop)
        branch_stop = stop | ({join} if join else set())
        fork_name = self.step_name(name, ident, "parallel", use_id=False)
        results = []
        for target in targets:
            branch_label = self.unique(f"branch_{_slug(ctx.nodes[target].get('name'))}"[:32].rstrip("_"))
            steps, _halt = self.walk(ctx, target, branch_stop)
            results.append((branch_label, steps))
        branches = {label: {"do": steps} for label, steps in results if steps}
        became = f"parallel branches {fork_name!r}, joined when all finish"
        reasons = []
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
        join = self.find_join(ctx, [f.target for f in flows], stop)
        branch_stop = stop | ({join} if join else set())
        decide = self.step_name(f"decide {name}" if name else "", ident, "decide", use_id=False)
        switch = self.step_name(f"switch {name}" if name else "", ident, "switch", use_id=False)
        lane = self.lane_for(ctx, ident)
        agent_binding = self.binding("agent", lane, decide)
        default_id = node.get("default")
        labels: list[str] = []
        walked: list[tuple[_Flow, str, list[dict[str, Any]], str]] = []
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
        cases: list[dict[str, Any]] = []
        default: Any = None
        reasons = []
        end_only: list[_Flow] = []
        for flow, label, steps, halt in walked:
            is_default = flow.id == default_id
            if not steps and halt != "stop":
                if is_default:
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
                        }
                    }
                ]
                self.binding_info[agent_binding]["used_by"].append(pad)
                reasons.append(
                    f"the empty path '{label}' got a placeholder step because a case needs at least one step"
                )
            if is_default:
                default = steps
            else:
                cases.append({"when": f'${decide}.output.choice == "{label}"', "do": steps})
        for flow in end_only:
            label = labels[[w[0].id for w in walked].index(flow.id)]
            if default is None:
                default = "end"
            else:
                reasons.append(
                    f"the path '{label}' ends the process directly; only a default case can end it, so it is not carried"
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
        items: list[dict[str, Any]] = []
        if not cases:
            if isinstance(default, list):
                items = default
            became = "no switch: only one path holds steps"
        else:
            decide_body = {
                "agent": f"$bindings.{agent_binding}",
                "task": task,
                "output_schema": {"choice": list(labels)},
            }
            cases_out = cases + ([{"default": default}] if default is not None else [])
            items = [{decide: decide_body}, {switch: {"switch": cases_out}}]
            became = f"agent step {decide!r} that picks the path, then switch {switch!r}"
        outcome = "mapped" if tag == "exclusiveGateway" else "approximated"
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
                "mapped",
                f"path '{label}'" + (" (default)" if flow.id == default_id else ""),
                None,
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
    if process_id:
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

    for ctx in converter.containers:
        for ident, node in ctx.nodes.items():
            if ident in converter.entries or ident in converter.done:
                continue
            tag = _local(node)
            if tag == "boundaryEvent":
                kinds = ", ".join(_event_definitions(node)) or "plain"
                converter.record(
                    ident,
                    tag,
                    node.get("name") or "",
                    "not_carried",
                    reason=(
                        f"a {kinds} boundary event on {node.get('attachedToRef')!r} is not supported; "
                        "the task runs without it and the path leaving it is dropped"
                    ),
                )
            elif tag == "startEvent":
                converter.record(ident, tag, node.get("name") or "", "mapped", became="the trigger: manual start")
            else:
                converter.record(
                    ident,
                    tag,
                    node.get("name") or "",
                    "not_carried",
                    reason="not reachable from a start event along a carried path",
                )
        for ident, tag, name in ctx.artifacts:
            converter.record(ident, tag, name, "ignored", reason="documentation or data, not process logic")
        for ident, tag, name in ctx.unknown:
            converter.record(ident, tag, name, "ignored", reason="an element type the importer does not read")
        for flow in ctx.flows.values():
            if flow.source not in ctx.nodes or flow.target not in ctx.nodes:
                converter.record(
                    flow.id, "sequenceFlow", flow.name, "ignored", reason="connects to an element outside this process"
                )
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
