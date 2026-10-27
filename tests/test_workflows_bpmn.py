from __future__ import annotations

import tracemalloc

import pytest

from src.workflows.bpmn import MAX_BPMN_BYTES, BpmnImportError, convert_bpmn
from src.workflows.validator import iter_steps, validate_definition

NS = 'xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"'


def _process(body: str, attrs: str = 'id="p" name="Demo"') -> str:
    return f'<?xml version="1.0"?><bpmn:definitions {NS} id="d"><bpmn:process {attrs}>{body}</bpmn:process></bpmn:definitions>'


def _flows(*pairs: tuple[str, str] | tuple[str, str, str]) -> str:
    out = []
    for index, pair in enumerate(pairs):
        label = f' name="{pair[2]}"' if len(pair) == 3 else ""
        out.append(f'<bpmn:sequenceFlow id="f{index}" sourceRef="{pair[0]}" targetRef="{pair[1]}"{label}/>')
    return "".join(out)


def _convert(body: str, attrs: str = 'id="p" name="Demo"'):
    imported = convert_bpmn(_process(body, attrs))
    assert validate_definition(imported.draft).valid, validate_definition(imported.draft).errors
    return imported


def _entry(imported, ident):
    return next(e for e in imported.report["elements"] if e["id"] == ident)


def _names(imported):
    return [name for name, _ in iter_steps(imported.draft["do"])]


def test_tasks_become_human_and_agent_steps_with_placeholder_bindings_per_lane():
    imported = _convert(
        '<bpmn:laneSet id="ls"><bpmn:lane id="l1" name="Finance"><bpmn:flowNodeRef>u</bpmn:flowNodeRef></bpmn:lane>'
        '<bpmn:lane id="l2" name="Robots"><bpmn:flowNodeRef>svc</bpmn:flowNodeRef></bpmn:lane></bpmn:laneSet>'
        '<bpmn:startEvent id="s"/><bpmn:userTask id="u" name="Check totals"><bpmn:documentation>Look twice</bpmn:documentation></bpmn:userTask>'
        '<bpmn:serviceTask id="svc" name="Post to ledger"/><bpmn:scriptTask id="sc" name="Tidy up"><bpmn:script>run()</bpmn:script></bpmn:scriptTask>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "u"), ("u", "svc"), ("svc", "sc"), ("sc", "e"))
    )
    steps = {name: body for name, body in iter_steps(imported.draft["do"])}
    assert steps["check_totals"] == {"human": "$bindings.person_finance", "task": "Check totals - Look twice"}
    assert steps["post_to_ledger"]["agent"] == "$bindings.agent_robots"
    assert "run()" not in steps["tidy_up"]["task"]
    assert imported.draft["bindings"]["person_finance"] == {"person": "unassigned"}
    to_fill = {b["name"]: b for b in imported.report["bindings_to_fill"]}
    assert to_fill["person_finance"]["lane"] == "Finance" and to_fill["person_finance"]["used_by"] == ["check_totals"]
    assert _entry(imported, "svc")["outcome"] == "approximated" and _entry(imported, "svc")["needs_binding"]
    assert _entry(imported, "u")["outcome"] == "mapped"
    assert _entry(imported, "sc")["reason"]


def test_exclusive_gateway_becomes_a_deciding_agent_and_a_switch_with_the_default():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:exclusiveGateway id="g" name="Approved?" default="no"/>'
        '<bpmn:userTask id="a" name="Pay"/><bpmn:userTask id="b" name="Ask again"/><bpmn:exclusiveGateway id="m"/>'
        '<bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="yes" name="Yes" sourceRef="g" targetRef="a"><bpmn:conditionExpression>${amount &lt; 5}</bpmn:conditionExpression></bpmn:sequenceFlow>'
        '<bpmn:sequenceFlow id="no" name="No" sourceRef="g" targetRef="b"/>'
        '<bpmn:sequenceFlow id="x1" sourceRef="s" targetRef="g"/><bpmn:sequenceFlow id="x2" sourceRef="a" targetRef="m"/>'
        '<bpmn:sequenceFlow id="x3" sourceRef="b" targetRef="m"/><bpmn:sequenceFlow id="x4" sourceRef="m" targetRef="e"/>'
    )
    by_name = dict(iter_steps(imported.draft["do"]))
    decide = by_name["decide_approved"]
    assert decide["output_schema"] == {"choice": ["yes", "no"]}
    assert "amount" in decide["task"]
    cases = by_name["switch_approved"]["switch"]
    assert cases[0]["when"] == '$decide_approved.output.choice == "yes"'
    assert "pay" in [n for n, _ in iter_steps(cases[0]["do"])]
    assert "ask_again" in [n for n, _ in iter_steps(cases[1]["default"])]
    assert _entry(imported, "g")["outcome"] == "approximated"


def test_exclusive_gateway_whose_other_path_ends_the_process_gets_default_end():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:exclusiveGateway id="g" default="stop"/><bpmn:userTask id="a" name="Go on"/>'
        '<bpmn:endEvent id="e1"/><bpmn:endEvent id="e2"/>'
        '<bpmn:sequenceFlow id="ok" name="ok" sourceRef="g" targetRef="a"/><bpmn:sequenceFlow id="stop" name="stop" sourceRef="g" targetRef="e2"/>'
        + _flows(("s", "g"), ("a", "e1"))
    )
    body = imported.draft["do"][1]
    assert next(iter(body.values()))["switch"][-1] == {"default": "end"}


def test_parallel_gateway_becomes_a_fork_joined_on_all():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:parallelGateway id="split" name="Fan out"/><bpmn:userTask id="a" name="Left"/>'
        '<bpmn:userTask id="b" name="Right"/><bpmn:parallelGateway id="join"/><bpmn:userTask id="c" name="After"/>'
        '<bpmn:endEvent id="e"/>'
        + _flows(
            ("s", "split"), ("split", "a"), ("split", "b"), ("a", "join"), ("b", "join"), ("join", "c"), ("c", "e")
        )
    )
    top = [next(iter(i)) for i in imported.draft["do"]]
    assert top == ["fan_out", "after"]
    branches = imported.draft["do"][0]["fan_out"]["fork"]
    assert len(branches) == 2 and all("do" in b for b in branches.values())
    assert _entry(imported, "split")["outcome"] == "mapped"


def test_inclusive_gateway_is_reported_as_approximated_by_an_exclusive_choice():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:inclusiveGateway id="g" name="Any"/><bpmn:userTask id="a" name="One"/>'
        '<bpmn:userTask id="b" name="Two"/><bpmn:endEvent id="e1"/><bpmn:endEvent id="e2"/>'
        + _flows(("s", "g"), ("g", "a"), ("g", "b"), ("a", "e1"), ("b", "e2"))
    )
    entry = _entry(imported, "g")
    assert entry["outcome"] == "approximated" and "several paths" in entry["reason"]


def test_a_bounded_loop_becomes_a_for_step_and_an_unbounded_cycle_is_reported():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="t" name="Poll"><bpmn:standardLoopCharacteristics loopMaximum="4"/></bpmn:serviceTask>'
        '<bpmn:userTask id="r" name="Review"/><bpmn:exclusiveGateway id="g"/><bpmn:endEvent id="e"/>'
        '<bpmn:sequenceFlow id="back" name="redo" sourceRef="g" targetRef="r"/>'
        '<bpmn:sequenceFlow id="fwd" name="done" sourceRef="g" targetRef="e"/>'
        + _flows(("s", "t"), ("t", "r"), ("r", "g"))
    )
    loop = imported.draft["do"][0]["repeat_poll"]["for"]
    assert loop["max_iterations"] == 4 and loop["while"] is True and "poll" in [n for n, _ in iter_steps(loop["do"])]
    assert _entry(imported, "t")["outcome"] == "approximated"
    back = _entry(imported, "back")
    assert back["outcome"] == "not_carried" and "no known bound" in back["reason"]
    assert _names(imported).count("review") == 1


def test_a_loop_beyond_the_language_maximum_is_capped_and_a_task_without_maximum_runs_once():
    capped = _convert(
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="t" name="Many"><bpmn:multiInstanceLoopCharacteristics><bpmn:loopCardinality>500</bpmn:loopCardinality></bpmn:multiInstanceLoopCharacteristics></bpmn:serviceTask>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "t"), ("t", "e"))
    )
    assert capped.draft["do"][0]["repeat_many"]["for"]["max_iterations"] == 20
    once = _convert(
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="t" name="Each"><bpmn:multiInstanceLoopCharacteristics/></bpmn:serviceTask>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "t"), ("t", "e"))
    )
    assert "for" not in once.draft["do"][0]["each"]
    assert "runs once" in _entry(once, "t")["reason"]


def test_subprocess_is_inlined_and_unsupported_elements_are_reported_with_a_reason():
    imported = _convert(
        '<bpmn:startEvent id="s"><bpmn:timerEventDefinition><bpmn:timeCycle>R/P1D</bpmn:timeCycle></bpmn:timerEventDefinition></bpmn:startEvent>'
        '<bpmn:subProcess id="sp" name="Inner work"><bpmn:startEvent id="ss"/><bpmn:userTask id="iu" name="Do it"/><bpmn:endEvent id="se"/>'
        + _flows(("ss", "iu"), ("iu", "se")).replace('id="f0"', 'id="sf0"').replace('id="f1"', 'id="sf1"')
        + '</bpmn:subProcess><bpmn:boundaryEvent id="bd" attachedToRef="sp"><bpmn:errorEventDefinition/></bpmn:boundaryEvent>'
        '<bpmn:intermediateCatchEvent id="wait" name="Wait"><bpmn:messageEventDefinition/></bpmn:intermediateCatchEvent>'
        '<bpmn:callActivity id="ca" name="Other" calledElement="other"/><bpmn:receiveTask id="rt" name="Listen"/>'
        '<bpmn:userTask id="last" name="Last"/><bpmn:textAnnotation id="ta"><bpmn:text>x</bpmn:text></bpmn:textAnnotation>'
        '<bpmn:endEvent id="e"/>'
        + _flows(("s", "sp"), ("sp", "wait"), ("wait", "ca"), ("ca", "rt"), ("rt", "last"), ("last", "e"))
    )
    assert imported.draft["trigger"] == {"manual": True}
    assert imported.draft["do"][0] == {
        "inner_work": {"do": [{"do_it": imported.draft["do"][0]["inner_work"]["do"][0]["do_it"]}]}
    }
    for ident in ("s", "bd", "wait", "ca", "rt"):
        entry = _entry(imported, ident)
        assert entry["outcome"] == "not_carried" and entry["reason"], ident
    assert "R/P1D" in _entry(imported, "s")["reason"]
    assert _entry(imported, "ta")["outcome"] == "ignored"
    assert _names(imported) == ["inner_work", "do_it", "last"]


def test_every_element_of_the_process_is_in_the_report():
    body = (
        '<bpmn:startEvent id="s"/><bpmn:userTask id="a" name="A"/><bpmn:boundaryEvent id="bd" attachedToRef="a"><bpmn:timerEventDefinition/></bpmn:boundaryEvent>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "a"), ("a", "e"))
    )
    imported = _convert(body)
    reported = {e["id"] for e in imported.report["elements"]}
    assert {"s", "a", "bd", "e"} <= reported
    assert sum(imported.report["summary"].values()) == len(imported.report["elements"])


def test_text_from_the_file_cannot_become_a_reference_or_break_the_draft():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:userTask id="a" name="Pay $bindings.x and ${secret} $run.id"><bpmn:documentation>$step.output</bpmn:documentation></bpmn:userTask>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "a"), ("a", "e")),
        attrs='id="p" name="Café Über $x"',
    )
    task = next(iter(imported.draft["do"][0].values()))["task"]
    assert "$" not in task
    assert imported.draft["workflow"] == "cafe-uber-x"


def test_several_processes_pick_the_requested_one_and_report_the_rest():
    xml = (
        f'<bpmn:definitions {NS} id="d"><bpmn:process id="one" name="One"><bpmn:startEvent id="s1"/><bpmn:userTask id="a" name="A"/>'
        '<bpmn:sequenceFlow id="f1" sourceRef="s1" targetRef="a"/></bpmn:process>'
        '<bpmn:process id="two" name="Two"><bpmn:startEvent id="s2"/><bpmn:userTask id="b" name="B"/>'
        '<bpmn:sequenceFlow id="f2" sourceRef="s2" targetRef="b"/></bpmn:process></bpmn:definitions>'
    )
    assert convert_bpmn(xml).draft["workflow"] == "one"
    second = convert_bpmn(xml, "two")
    assert second.draft["workflow"] == "two"
    assert _entry(second, "one")["outcome"] == "not_carried"
    with pytest.raises(BpmnImportError):
        convert_bpmn(xml, "missing")


def test_a_process_with_nothing_to_carry_is_refused():
    with pytest.raises(BpmnImportError, match="nothing was converted"):
        convert_bpmn(_process('<bpmn:startEvent id="s"/><bpmn:endEvent id="e"/>' + _flows(("s", "e"))))


def test_a_branch_that_ends_the_process_does_not_fall_through_to_later_work():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:exclusiveGateway id="H"/><bpmn:task id="B" name="B"/>'
        '<bpmn:task id="C" name="C"/><bpmn:task id="Abort" name="Abort"/><bpmn:exclusiveGateway id="J"/>'
        '<bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/>'
        + _flows(
            ("S", "G"),
            ("G", "H"),
            ("G", "B"),
            ("H", "C"),
            ("H", "Abort"),
            ("C", "J"),
            ("B", "J"),
            ("J", "Pay"),
            ("Pay", "E2"),
            ("Abort", "E1"),
        )
    )
    assert "abort" not in _names(imported)
    entry = _entry(imported, "H")
    assert entry["outcome"] == "approximated" and "ends the process" in entry["reason"]
    assert _names(imported).count("pay") == 1 and "c" in _names(imported)


def test_an_exclusive_merge_after_a_fork_is_reported_and_never_a_silent_all_join():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:parallelGateway id="G"/><bpmn:task id="A" name="A"/><bpmn:task id="B" name="B"/>'
        '<bpmn:exclusiveGateway id="J"/><bpmn:task id="Charge" name="Charge"/><bpmn:endEvent id="E"/>'
        + _flows(("S", "G"), ("G", "A"), ("G", "B"), ("A", "J"), ("B", "J"), ("J", "Charge"), ("Charge", "E"))
    )
    entry = _entry(imported, "G")
    assert entry["outcome"] == "approximated" and "not a parallel join" in entry["reason"]


def test_a_condition_on_a_single_outgoing_flow_is_carried_as_a_switch():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:task id="R" name="Review"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E"/>'
        '<bpmn:sequenceFlow id="a" sourceRef="S" targetRef="R"/>'
        '<bpmn:sequenceFlow id="b" sourceRef="R" targetRef="Pay"><bpmn:conditionExpression>false</bpmn:conditionExpression></bpmn:sequenceFlow>'
        '<bpmn:sequenceFlow id="c" sourceRef="Pay" targetRef="E"/>'
    )
    top = [next(iter(i)) for i in imported.draft["do"]]
    assert top == ["review", "decide_review", "switch_review"]
    assert "false" in imported.draft["do"][1]["decide_review"]["task"]
    assert _entry(imported, "R")["outcome"] == "approximated"


def test_a_rejecting_loop_through_a_gateway_reports_the_lost_decision():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:task id="R" name="Review"/><bpmn:exclusiveGateway id="G" name="OK?"/><bpmn:endEvent id="E"/>'
        '<bpmn:sequenceFlow id="a" sourceRef="S" targetRef="R"/><bpmn:sequenceFlow id="b" sourceRef="R" targetRef="G"/>'
        '<bpmn:sequenceFlow id="c" name="no" sourceRef="G" targetRef="R"><bpmn:conditionExpression>!ok</bpmn:conditionExpression></bpmn:sequenceFlow>'
        '<bpmn:sequenceFlow id="d" name="yes" sourceRef="G" targetRef="E"><bpmn:conditionExpression>ok</bpmn:conditionExpression></bpmn:sequenceFlow>'
    )
    gateway = _entry(imported, "G")
    assert gateway["outcome"] == "approximated" and "decision" in gateway["reason"]
    assert _names(imported) == ["review"]


def test_huge_loop_numbers_are_capped_with_a_report_entry_instead_of_crashing():
    huge = "9" * 5000
    for characteristics in (
        f'<bpmn:standardLoopCharacteristics loopMaximum="{huge}"/>',
        f"<bpmn:multiInstanceLoopCharacteristics><bpmn:loopCardinality>{huge}</bpmn:loopCardinality></bpmn:multiInstanceLoopCharacteristics>",
        '<bpmn:standardLoopCharacteristics loopMaximum="²"/>',
    ):
        imported = _convert(
            f'<bpmn:startEvent id="s"/><bpmn:serviceTask id="t" name="T">{characteristics}</bpmn:serviceTask><bpmn:endEvent id="e"/>'
            + _flows(("s", "t"), ("t", "e"))
        )
        entry = _entry(imported, "t")
        assert entry["outcome"] == "approximated" and entry["reason"]
        loop = imported.draft["do"][0].get("repeat_t")
        assert loop is None or loop["for"]["max_iterations"] == 20


def test_assignee_hints_and_dropped_content_are_carried_into_the_report():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:userTask id="A" name="Approve" xmlns:camunda="http://camunda.org/schema/1.0/bpmn" camunda:assignee="alice">'
        "<bpmn:potentialOwner><bpmn:resourceAssignmentExpression><bpmn:formalExpression>bob</bpmn:formalExpression>"
        "</bpmn:resourceAssignmentExpression></bpmn:potentialOwner><bpmn:extensionElements><x/></bpmn:extensionElements></bpmn:userTask>"
        '<bpmn:exclusiveGateway id="G"><bpmn:documentation>decide well</bpmn:documentation></bpmn:exclusiveGateway>'
        '<bpmn:task id="T" name="Next"/><bpmn:endEvent id="E"/>'
        + _flows(("S", "A"), ("A", "G"), ("G", "T"), ("T", "E"))
    )
    entry = _entry(imported, "A")
    assert "alice" in entry["reason"] and "bob" in entry["reason"] and "extension elements" in entry["reason"]
    hints = imported.report["bindings_to_fill"][0]["hints"]
    assert any("alice" in h for h in hints) and any("bob" in h for h in hints)
    gateway = _entry(imported, "G")
    assert gateway["outcome"] == "approximated" and "decide well" in gateway["reason"]


def test_definition_level_elements_pools_and_the_path_after_a_dropped_boundary_event_are_reported():
    xml = (
        f'<bpmn:definitions {NS}><bpmn:message id="m1" name="Msg"/><bpmn:collaboration id="c">'
        '<bpmn:participant id="pa" name="Pool" processRef="p"/><bpmn:messageFlow id="mf" sourceRef="T" targetRef="x"/></bpmn:collaboration>'
        '<bpmn:process id="p"><bpmn:startEvent id="S"/><bpmn:task id="T" name="T"/><bpmn:endEvent id="E"/>'
        '<bpmn:subProcess id="ev" triggeredByEvent="true"><bpmn:startEvent id="es"/><bpmn:task id="et"/></bpmn:subProcess>'
        '<bpmn:subProcess id="orph"><bpmn:task id="ot"/></bpmn:subProcess>'
        '<bpmn:boundaryEvent id="bd" attachedToRef="T"><bpmn:timerEventDefinition/></bpmn:boundaryEvent>'
        '<bpmn:task id="esc" name="Escalate"/><bpmn:sequenceFlow id="bf" sourceRef="bd" targetRef="esc"/>'
        + _flows(("S", "T"), ("T", "E"))
        + "</bpmn:process></bpmn:definitions>"
    )
    imported = convert_bpmn(xml)
    by_id = {e["id"]: e for e in imported.report["elements"]}
    for ident in ("m1", "c", "pa", "mf", "ev", "orph", "ot", "esc", "bd"):
        assert ident in by_id and by_id[ident]["reason"], ident
    assert "event sub-process" in by_id["ev"]["reason"]
    assert "Escalate" in by_id["bd"]["reason"]
    assert any("sequence flows in total" in note for note in imported.report["notes"])
    assert sum(imported.report["summary"].values()) == len(imported.report["elements"])


def test_an_empty_process_id_is_a_given_id_and_refused():
    xml = _process('<bpmn:startEvent id="s"/><bpmn:task id="t"/>' + _flows(("s", "t")))
    with pytest.raises(BpmnImportError, match="no process with id"):
        convert_bpmn(xml, "")


def test_namespace_and_attribute_expansion_is_refused_before_it_is_parsed():
    was_tracing = tracemalloc.is_tracing()
    tracemalloc.start()
    xml = (
        f'<bpmn:definitions {NS} xmlns:x="{"u" * 16000}" '
        + " ".join(f'x:a{i}=""' for i in range(1000))
        + '><bpmn:process id="p"/></bpmn:definitions>'
    )
    assert len(xml) < 30_000
    with pytest.raises(BpmnImportError):
        convert_bpmn(xml)
    peak = tracemalloc.get_traced_memory()[1]
    if not was_tracing:
        tracemalloc.stop()
    assert peak < 5 * 1024 * 1024


def test_many_attributes_on_one_element_long_names_and_non_utf8_files_are_refused():
    many = " ".join(f'a{i}=">"' for i in range(60))
    with pytest.raises(BpmnImportError, match="too many attributes"):
        convert_bpmn(f'<bpmn:definitions {NS} {many}><bpmn:process id="p"/></bpmn:definitions>')
    with pytest.raises(BpmnImportError, match="longer than"):
        convert_bpmn(f'<bpmn:definitions {NS} {"n" * 150}="1"><bpmn:process id="p"/></bpmn:definitions>')
    with pytest.raises(BpmnImportError, match="UTF-8"):
        convert_bpmn(f"<bpmn:definitions {NS}/>".encode("utf-16"))


def test_a_file_with_a_megabyte_of_whitespace_inside_a_tag_is_scanned_in_one_advancing_pass(monkeypatch):
    from src.workflows import bpmn

    calls = []

    class Counting:
        def match(self, text, position):
            calls.append(position)
            return bpmn._ATTRIBUTE_PATTERN.match(text, position)

    monkeypatch.setattr(bpmn, "_ATTRIBUTE_PATTERN", bpmn._ATTRIBUTE, raising=False)
    monkeypatch.setattr(bpmn, "_ATTRIBUTE", Counting())
    for padding in (" ", "\n", "\t"):
        calls.clear()
        xml = f'<bpmn:definitions {NS}{padding * 1_000_000}><bpmn:process id="p"/></bpmn:definitions>'
        with pytest.raises(BpmnImportError, match="nothing was converted"):
            convert_bpmn(xml)
        assert len(calls) <= 6 and max(calls) < 100


def test_a_parallel_branch_that_can_end_the_process_before_the_join_is_refused():
    body = (
        '<bpmn:startEvent id="S"/><bpmn:parallelGateway id="P" name="Split"/><bpmn:task id="A" name="A"/>'
        '<bpmn:exclusiveGateway id="G" default="g1"/><bpmn:task id="B" name="B"/><bpmn:parallelGateway id="J"/>'
        '<bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/>'
        '<bpmn:sequenceFlow id="g1" name="join" sourceRef="G" targetRef="J"/>'
        + _flows(("S", "P"), ("P", "A"), ("P", "B"), ("A", "G"), ("G", "E1"), ("B", "J"), ("J", "Pay"), ("Pay", "E2"))
    )
    with pytest.raises(BpmnImportError, match="ends the process while the other branches join"):
        convert_bpmn(_process(body))


def test_a_guarded_branch_whose_condition_can_end_the_path_before_the_join_is_refused():
    body = (
        '<bpmn:startEvent id="S"/><bpmn:parallelGateway id="P"/><bpmn:task id="A" name="A"/><bpmn:task id="X" name="X"/>'
        '<bpmn:task id="B" name="B"/><bpmn:parallelGateway id="J"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E"/>'
        '<bpmn:sequenceFlow id="ax" name="approved" sourceRef="A" targetRef="X"><bpmn:conditionExpression>ok</bpmn:conditionExpression></bpmn:sequenceFlow>'
        + _flows(("S", "P"), ("P", "A"), ("P", "B"), ("X", "J"), ("B", "J"), ("J", "Pay"), ("Pay", "E"))
    )
    with pytest.raises(BpmnImportError, match="ends the process while the other branches join"):
        convert_bpmn(_process(body))


def test_a_gateway_whose_paths_all_end_directly_is_reported_approximated_without_an_unused_binding():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:task id="T" name="Check"/><bpmn:exclusiveGateway id="G" name="Approved?"/>'
        '<bpmn:endEvent id="EA"/><bpmn:endEvent id="ER"/>'
        '<bpmn:sequenceFlow id="ga" name="approved" sourceRef="G" targetRef="EA"/>'
        '<bpmn:sequenceFlow id="gr" name="rejected" sourceRef="G" targetRef="ER"/>' + _flows(("S", "T"), ("T", "G"))
    )
    gateway = _entry(imported, "G")
    assert gateway["outcome"] == "approximated" and "choice between the paths is not carried" in gateway["reason"]
    assert _entry(imported, "ga")["outcome"] == "approximated"
    assert [b["kind"] for b in imported.report["bindings_to_fill"]] == ["person"]
    assert list(imported.draft["bindings"]) == ["person"]


def test_paths_beyond_the_caps_of_a_choice_and_a_fork_get_their_own_not_carried_entries():
    count = 17
    targets = "".join(f'<bpmn:task id="T{i}" name="T{i}"/>' for i in range(count))
    flows = "".join(
        f'<bpmn:sequenceFlow id="c{i}" name="p{i}" sourceRef="G" targetRef="T{i}"/>'
        f'<bpmn:sequenceFlow id="d{i}" sourceRef="T{i}" targetRef="E"/>'
        for i in range(count)
    )
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:endEvent id="E"/>'
        + targets
        + flows
        + _flows(("S", "G"))
    )
    assert _entry(imported, "c16")["outcome"] == "not_carried" and "at most 16" in _entry(imported, "c16")["reason"]
    forks = "".join(f'<bpmn:sequenceFlow id="c{i}" sourceRef="P" targetRef="T{i}"/>' for i in range(9))
    ends = "".join(f'<bpmn:sequenceFlow id="d{i}" sourceRef="T{i}" targetRef="E"/>' for i in range(9))
    fork = _convert(
        '<bpmn:startEvent id="S"/><bpmn:parallelGateway id="P"/><bpmn:endEvent id="E"/>'
        + "".join(f'<bpmn:task id="T{i}" name="T{i}"/>' for i in range(9))
        + forks
        + ends
        + _flows(("S", "P"))
    )
    assert _entry(fork, "c8")["outcome"] == "not_carried" and "at most 8" in _entry(fork, "c8")["reason"]


def test_a_path_dropped_because_it_ends_the_process_is_reported_not_carried_with_its_bindings_released():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:exclusiveGateway id="H"/><bpmn:task id="B" name="B"/>'
        '<bpmn:task id="C" name="C"/><bpmn:serviceTask id="Abort" name="Abort"/><bpmn:exclusiveGateway id="J"/>'
        '<bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/>'
        + _flows(
            ("S", "G"),
            ("G", "H"),
            ("G", "B"),
            ("H", "C"),
            ("H", "Abort"),
            ("C", "J"),
            ("B", "J"),
            ("J", "Pay"),
            ("Pay", "E2"),
            ("Abort", "E1"),
        )
    )
    abort = _entry(imported, "Abort")
    assert abort["outcome"] == "not_carried" and abort["became"] is None and abort["needs_binding"] == []
    assert "abort" not in _names(imported)
    for binding in imported.report["bindings_to_fill"]:
        assert "abort" not in binding["used_by"]
    assert all(name in imported.draft["bindings"] for name in (b["name"] for b in imported.report["bindings_to_fill"]))


def test_a_condition_flow_named_stop_or_otherwise_gets_distinct_choices():
    for label in ("Stop", "Otherwise", "stop"):
        imported = _convert(
            '<bpmn:startEvent id="S"/><bpmn:task id="R" name="Review"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E"/>'
            '<bpmn:sequenceFlow id="a" sourceRef="S" targetRef="R"/>'
            f'<bpmn:sequenceFlow id="b" name="{label}" sourceRef="R" targetRef="Pay"><bpmn:conditionExpression>false</bpmn:conditionExpression></bpmn:sequenceFlow>'
            '<bpmn:sequenceFlow id="c" sourceRef="Pay" targetRef="E"/>'
        )
        choices = imported.draft["do"][1]["decide_" + label.lower()]["output_schema"]["choice"]
        assert len(set(choices)) == 2


def test_zero_padded_loop_numbers_keep_their_value():
    imported = _convert(
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="t" name="T"><bpmn:standardLoopCharacteristics loopMaximum="0000003"/></bpmn:serviceTask>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "t"), ("t", "e"))
    )
    assert imported.draft["do"][0]["repeat_t"]["for"]["max_iterations"] == 3
    zero = _convert(
        '<bpmn:startEvent id="s"/><bpmn:serviceTask id="t" name="T"><bpmn:standardLoopCharacteristics loopMaximum="000"/></bpmn:serviceTask>'
        '<bpmn:endEvent id="e"/>' + _flows(("s", "t"), ("t", "e"))
    )
    assert "for" not in zero.draft["do"][0]["t"]


def test_a_condition_on_a_flow_into_the_enclosing_join_still_guards_the_work_after_the_join():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:task id="Review" name="Review"/><bpmn:task id="Other" name="Other"/>'
        '<bpmn:exclusiveGateway id="J"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E"/>'
        '<bpmn:sequenceFlow id="s1" sourceRef="S" targetRef="G"/><bpmn:sequenceFlow id="g1" name="a" sourceRef="G" targetRef="Review"/>'
        '<bpmn:sequenceFlow id="g2" name="b" sourceRef="G" targetRef="Other"/>'
        '<bpmn:sequenceFlow id="r1" sourceRef="Review" targetRef="J"><bpmn:conditionExpression>false</bpmn:conditionExpression></bpmn:sequenceFlow>'
        '<bpmn:sequenceFlow id="o1" sourceRef="Other" targetRef="J"/><bpmn:sequenceFlow id="j1" sourceRef="J" targetRef="Pay"/>'
        '<bpmn:sequenceFlow id="p1" sourceRef="Pay" targetRef="E"/>'
    )
    flow = _entry(imported, "r1")
    assert flow["outcome"] == "approximated" and "workflow ends" in flow["reason"]
    outer = next(body["switch"] for name, body in iter_steps(imported.draft["do"]) if name.startswith("switch"))
    review_case = next(c for c in outer if "Review" in str(c) or "review" in str(c))
    inner_switch = next(body["switch"] for name, body in iter_steps(review_case["do"]) if "switch" in body)
    assert inner_switch[-1] == {"default": "end"}
    assert _names(imported).count("pay") == 1
    assert _entry(imported, "Review")["outcome"] == "approximated"


def test_a_terminating_path_beside_a_default_that_goes_on_is_refused_instead_of_running_later_work():
    body = (
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:exclusiveGateway id="H" default="hc"/>'
        '<bpmn:task id="B" name="B"/><bpmn:task id="C" name="C"/><bpmn:task id="Abort" name="Abort"/>'
        '<bpmn:exclusiveGateway id="J"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/>'
        '<bpmn:sequenceFlow id="hc" sourceRef="H" targetRef="C"/>'
        + _flows(
            ("S", "G"),
            ("G", "H"),
            ("G", "B"),
            ("H", "Abort"),
            ("C", "J"),
            ("B", "J"),
            ("J", "Pay"),
            ("Pay", "E2"),
            ("Abort", "E1"),
        )
    )
    with pytest.raises(BpmnImportError, match="ends the process after"):
        convert_bpmn(_process(body))


def test_a_discarded_conditional_path_releases_its_conditional_flow_entry_too():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:exclusiveGateway id="H"/><bpmn:task id="B" name="B"/>'
        '<bpmn:task id="C" name="C"/><bpmn:task id="Abort" name="Abort"/><bpmn:task id="Cancel" name="Cancel"/>'
        '<bpmn:exclusiveGateway id="J"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/>'
        '<bpmn:sequenceFlow id="ac" sourceRef="Abort" targetRef="Cancel"><bpmn:conditionExpression>false</bpmn:conditionExpression></bpmn:sequenceFlow>'
        + _flows(
            ("S", "G"),
            ("G", "H"),
            ("G", "B"),
            ("H", "C"),
            ("H", "Abort"),
            ("C", "J"),
            ("B", "J"),
            ("J", "Pay"),
            ("Pay", "E2"),
            ("Cancel", "E1"),
        )
    )
    flow = _entry(imported, "ac")
    assert flow["outcome"] == "not_carried" and flow["became"] is None
    assert not any("abort" in n or "cancel" in n for n in _names(imported))


def test_two_paths_that_meet_only_at_the_final_end_event_are_both_kept():
    body = (
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:exclusiveGateway id="H" default="hc"/>'
        '<bpmn:task id="B" name="B"/><bpmn:task id="C" name="C"/><bpmn:task id="Abort" name="Abort"/>'
        '<bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/><bpmn:sequenceFlow id="hc" sourceRef="H" targetRef="C"/>'
        + _flows(("S", "G"), ("G", "H"), ("G", "B"), ("H", "Abort"), ("C", "E2"), ("B", "E2"), ("Abort", "E1"))
    )
    imported = _convert(body)
    assert {"abort", "c", "b"} <= set(_names(imported))


def test_a_direct_reject_path_beside_a_continuing_default_ends_the_workflow_instead_of_disappearing():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G" default="gp"/><bpmn:task id="Pay" name="Pay"/>'
        '<bpmn:endEvent id="E2"/><bpmn:endEvent id="ER"/><bpmn:sequenceFlow id="gp" name="ok" sourceRef="G" targetRef="Pay"/>'
        + _flows(("S", "G"), ("G", "ER"), ("Pay", "E2"))
    )
    top = [next(iter(i)) for i in imported.draft["do"]]
    assert "pay" not in top
    switch = next(i for i in imported.draft["do"] if "switch" in next(iter(i.values())))
    cases = next(iter(switch.values()))["switch"]
    assert cases[-1] == {"default": "end"}
    assert "pay" in [n for n, _ in iter_steps(cases[0]["do"])]


def test_conditions_of_a_discarded_gateway_are_released_with_it():
    imported = _convert(
        '<bpmn:startEvent id="S"/><bpmn:exclusiveGateway id="G"/><bpmn:exclusiveGateway id="H"/><bpmn:task id="B" name="B"/>'
        '<bpmn:task id="C" name="C"/><bpmn:task id="Abort" name="Abort"/><bpmn:exclusiveGateway id="K"/>'
        '<bpmn:task id="Cancel1" name="Cancel1"/><bpmn:task id="Cancel2" name="Cancel2"/><bpmn:exclusiveGateway id="J"/>'
        '<bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="E1"/><bpmn:endEvent id="E2"/>'
        '<bpmn:sequenceFlow id="k1" name="one" sourceRef="K" targetRef="Cancel1"><bpmn:conditionExpression>false</bpmn:conditionExpression></bpmn:sequenceFlow>'
        '<bpmn:sequenceFlow id="k2" name="two" sourceRef="K" targetRef="Cancel2"><bpmn:conditionExpression>true</bpmn:conditionExpression></bpmn:sequenceFlow>'
        + _flows(
            ("S", "G"),
            ("G", "H"),
            ("G", "B"),
            ("H", "C"),
            ("H", "Abort"),
            ("Abort", "K"),
            ("C", "J"),
            ("B", "J"),
            ("J", "Pay"),
            ("Pay", "E2"),
            ("Cancel1", "E1"),
            ("Cancel2", "E1"),
        )
    )
    for ident in ("k1", "k2"):
        entry = _entry(imported, ident)
        assert entry["outcome"] == "not_carried" and entry["became"] is None, ident
    assert not any("cancel" in n or "abort" in n for n in _names(imported))


def test_an_early_end_inside_a_sub_process_that_would_end_the_whole_workflow_is_refused():
    body = (
        '<bpmn:startEvent id="S"/><bpmn:subProcess id="Sub" name="Sub"><bpmn:startEvent id="SS"/>'
        '<bpmn:exclusiveGateway id="G" default="gp"/><bpmn:task id="Pay" name="Pay"/><bpmn:endEvent id="ES"/>'
        '<bpmn:endEvent id="ER"/><bpmn:sequenceFlow id="gp" sourceRef="G" targetRef="Pay"/>'
        '<bpmn:sequenceFlow id="i1" sourceRef="SS" targetRef="G"/><bpmn:sequenceFlow id="i2" sourceRef="G" targetRef="ER"/>'
        '<bpmn:sequenceFlow id="i3" sourceRef="Pay" targetRef="ES"/></bpmn:subProcess>'
        '<bpmn:task id="Notify" name="Notify"/><bpmn:endEvent id="E"/>'
        + _flows(("S", "Sub"), ("Sub", "Notify"), ("Notify", "E"))
    )
    with pytest.raises(BpmnImportError, match="skip the work after the sub-process"):
        convert_bpmn(_process(body))
    last = body.replace('<bpmn:task id="Notify" name="Notify"/>', "").replace(
        _flows(("S", "Sub"), ("Sub", "Notify"), ("Notify", "E")), _flows(("S", "Sub"), ("Sub", "E"))
    )
    imported = _convert(last)
    assert "pay" in _names(imported)


def test_a_sub_process_whose_branches_both_end_directly_is_converted_without_refusal():
    body = (
        '<bpmn:startEvent id="S"/><bpmn:subProcess id="Sub" name="Sub"><bpmn:startEvent id="SS"/>'
        '<bpmn:task id="Review" name="Review"/><bpmn:exclusiveGateway id="G"/><bpmn:endEvent id="EA"/><bpmn:endEvent id="ER"/>'
        '<bpmn:sequenceFlow id="i0" sourceRef="SS" targetRef="Review"/><bpmn:sequenceFlow id="i1" sourceRef="Review" targetRef="G"/>'
        '<bpmn:sequenceFlow id="i2" name="accepted" sourceRef="G" targetRef="EA"/>'
        '<bpmn:sequenceFlow id="i3" name="rejected" sourceRef="G" targetRef="ER"/></bpmn:subProcess>'
        '<bpmn:task id="Notify" name="Notify"/><bpmn:endEvent id="E"/>'
        + _flows(("S", "Sub"), ("Sub", "Notify"), ("Notify", "E"))
    )
    imported = _convert(body)
    assert _names(imported) == ["sub", "review", "notify"]


HOSTILE = {
    "external_entity": '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
    f'<bpmn:definitions {NS}><bpmn:process id="p" name="&x;"/></bpmn:definitions>',
    "billion_laughs": '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;">]>'
    f'<bpmn:definitions {NS}><bpmn:process id="p" name="&c;"/></bpmn:definitions>',
    "dtd_only": f"<!DOCTYPE d []><bpmn:definitions {NS}/>",
    "oversize": "<a>" + "x" * (MAX_BPMN_BYTES + 10) + "</a>",
    "too_deep": f"<bpmn:definitions {NS}>"
    + "<bpmn:subProcess>" * 60
    + "</bpmn:subProcess>" * 60
    + "</bpmn:definitions>",
    "too_many_elements": f"<bpmn:definitions {NS}>" + "<bpmn:task/>" * 6000 + "</bpmn:definitions>",
    "not_bpmn": "<root/>",
    "not_xml": "<a><b></a>",
    "empty": "  ",
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_or_malformed_files_are_refused_without_reading_anything(name):
    with pytest.raises(BpmnImportError):
        convert_bpmn(HOSTILE[name])
