from __future__ import annotations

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
