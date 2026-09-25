"""Properties of `app.chat.structured_output.validate` over generated answers.

The unit tests in `test_agent_structured_output.py` pin the shapes somebody thought of. This
file pins what has to hold for shapes nobody did: the code that finds the JSON in an agent's
answer (prose, fences, quoted examples, decoys, a turn cut off mid-value) was reviewed five
times, and each round found a shape the unit tests missed. Generation is seeded, so a failure
is reproducible: the message prints the answer.

* A well-formed answer of every shape yields exactly its outcome.
* An answer cut off anywhere inside the outcome is never accepted — not as a fragment of it,
  and not as a quoted example that came before it.
* A quoted example followed by a BROKEN outcome is never taken for the outcome.
"""

from __future__ import annotations

import json
import random

import pytest

from app.chat.structured_output import validate

_ANY = {"type": "json_schema", "schema": {}}
_CASES = 300

_WORDS = ["alpha", "beta", "gamma", "review", "merge", "PR", "2738", "blocked", "check", "ok"]
_STRING_ATOMS = ["a", "b", " ", "`", "{", "}", "[", "]", '"', "\\", "\n", ":", ",", "é", "1"]


def _string(rnd: random.Random) -> str:
    return "".join(rnd.choice(_STRING_ATOMS) for _ in range(rnd.randint(0, 8)))


def _value(rnd: random.Random, depth: int = 0):
    kinds = ["str", "int", "float", "bool", "null"] + (["list", "dict"] if depth < 3 else [])
    kind = rnd.choice(kinds)
    if kind == "str":
        return _string(rnd)
    if kind == "int":
        return rnd.randint(-5, 500)
    if kind == "float":
        return rnd.choice([0.5, -1.25, 3.0, 1e10])
    if kind == "bool":
        return rnd.choice([True, False])
    if kind == "null":
        return None
    if kind == "list":
        return [_value(rnd, depth + 1) for _ in range(rnd.randint(0, 4))]
    return {_string(rnd) or "k": _value(rnd, depth + 1) for _ in range(rnd.randint(0, 4))}


def _outcome(rnd: random.Random):
    while True:
        value = _value(rnd)
        if isinstance(value, (list, dict)) and value:
            return value


def _render(rnd: random.Random, value) -> str:
    style = rnd.choice(["compact", "pretty", "lines"])
    if style == "compact":
        return json.dumps(value, ensure_ascii=False)
    if style == "pretty":
        return json.dumps(value, indent=2, ensure_ascii=False)
    # one item per line at column 0, the way a model writes a long value
    return "\n".join(line.lstrip() for line in json.dumps(value, ensure_ascii=False, indent=1).splitlines())


def _prose(rnd: random.Random) -> str:
    lines = []
    for _ in range(rnd.randint(1, 5)):
        pick = rnd.random()
        if pick < 0.5:
            lines.append(" ".join(rnd.choice(_WORDS) for _ in range(rnd.randint(2, 9))))
        elif pick < 0.7:
            lines.append(f"{rnd.randint(1, 9)}. **{rnd.choice(_WORDS)}** - {rnd.choice(_WORDS)}")
        elif pick < 0.85:
            lines.append(f"[{rnd.choice(_WORDS)}](https://example.invalid/{rnd.randint(1, 99)}) - {rnd.choice(_WORDS)}")
        else:
            lines.append("{TODO} " + rnd.choice(_WORDS))
    return "\n".join(lines)


_EXAMPLE = {"example": True}
_EXAMPLE_FENCE = "```json\n" + json.dumps(_EXAMPLE) + "\n```"

_WELL_FORMED = {
    "bare": lambda rnd, o: f"{_prose(rnd)}\n\n{o}",
    "bare_after_a_comma": lambda rnd, o: f"{_prose(rnd)}\nChecking the previous state,\n{o}",
    "json_fence": lambda rnd, o: f"{_prose(rnd)}\n\n```json\n{o}\n```",
    "bare_fence": lambda rnd, o: f"{_prose(rnd)}\n\n```\n{o}\n```",
    "json_fence_then_prose": lambda rnd, o: f"{_prose(rnd)}\n```json\n{o}\n```\n{_prose(rnd)}",
    "json_fence_then_shell_json": lambda rnd, o: f'{_prose(rnd)}\n```json\n{o}\n```\nRun:\n```bash\n{{"foo": 1}}\n```',
    "after_a_stray_bash_fence": lambda rnd, o: f"{_prose(rnd)}\n```bash\nls\n{_prose(rnd)}\n```json\n{o}\n```",
    "after_a_prose_bracket": lambda rnd, o: f"{_prose(rnd)}\nProgress [1\n{o}",
    "after_a_complete_midline_value": lambda rnd, o: f"{_prose(rnd)}\nResult: {json.dumps(_EXAMPLE)}\n\n{o}",
    "example_then_fence": lambda rnd, o: (
        f"{_prose(rnd)}\n{_EXAMPLE_FENCE}\n{_prose(rnd)}\n```json\n{o}\n```\n{_prose(rnd)}"
    ),
}

# the head of an answer that stops INSIDE the outcome: what is written before it
_CUT_OFF = {
    "bare": lambda rnd: _prose(rnd) + "\n\n",
    "json_fence": lambda rnd: _prose(rnd) + "\n\n```json\n",
    "bare_fence": lambda rnd: _prose(rnd) + "\n\n```\n",
    "midline": lambda rnd: _prose(rnd) + "\n\nResult: ",
    "midline_in_a_fence": lambda rnd: _prose(rnd) + "\n\n```json\nResult: ",
    "after_an_example": lambda rnd: _prose(rnd) + f"\n{_EXAMPLE_FENCE}\n" + _prose(rnd) + "\n\n",
    "after_a_stray_bash_fence": lambda rnd: _prose(rnd) + "\n```bash\nls\n" + _prose(rnd) + "\n```json\n",
    # an outer value opened mid-line and far behind the cut-off outcome
    "far_behind_a_midline_opener": lambda rnd: _prose(rnd) + "\n\nResult: [\n" + "1,\n" * 500,
}


@pytest.mark.parametrize("shape", sorted(_WELL_FORMED))
def test_a_well_formed_answer_yields_exactly_its_outcome(shape):
    rnd = random.Random(f"well-formed-{shape}")
    for _ in range(_CASES):
        outcome = _outcome(rnd)
        answer = _WELL_FORMED[shape](rnd, _render(rnd, outcome))
        ok, parsed, err = validate(answer, _ANY)
        assert ok and parsed == outcome, f"{shape}: ok={ok} err={err!r}\n{answer!r}"


@pytest.mark.parametrize("shape", sorted(_CUT_OFF))
def test_an_answer_cut_off_inside_the_outcome_is_never_accepted(shape):
    rnd = random.Random(f"cut-off-{shape}")
    for _ in range(_CASES):
        rendered = _render(rnd, _outcome(rnd))
        answer = _CUT_OFF[shape](rnd) + rendered[: rnd.randint(1, len(rendered) - 1)]
        ok, parsed, _ = validate(answer, _ANY)
        assert not ok, f"{shape}: accepted {parsed!r}\n{answer!r}"


@pytest.mark.parametrize("wrap", ["bare", "fence"])
@pytest.mark.parametrize("breakage", ["missing_closer", "trailing_comma", "junk_closer"])
def test_a_broken_outcome_after_a_quoted_example_never_yields_the_example(wrap, breakage):
    rnd = random.Random(f"broken-{wrap}-{breakage}")
    for _ in range(_CASES):
        rendered = _render(rnd, _outcome(rnd))
        broken = {
            "missing_closer": rendered[:-1],
            "trailing_comma": rendered[:-1] + "," + rendered[-1],
            "junk_closer": rendered[:-1] + "x",
        }[breakage]
        tail = broken if wrap == "bare" else f"```json\n{broken}\n```"
        answer = f"{_prose(rnd)}\n{_EXAMPLE_FENCE}\n{_prose(rnd)}\n\n{tail}"
        ok, parsed, _ = validate(answer, _ANY)
        assert not (ok and parsed == _EXAMPLE), f"the example was taken over a broken outcome\n{answer!r}"


@pytest.mark.parametrize(
    "shape",
    ["bare", "json_fence", "after_an_example", "midline", "far_behind_a_midline_opener", "after_a_stray_bash_fence"],
)
def test_every_prefix_of_the_outcome_is_refused(shape):
    """Random cuts miss the boundaries between tokens — a literal cut to `nul`, a number
    cut to `1.` — so here EVERY strict prefix of a few outcomes is tried."""
    rnd = random.Random(f"every-prefix-{shape}")
    for _ in range(25):
        rendered = _render(rnd, _outcome(rnd))
        head = _CUT_OFF[shape](rnd)
        for cut in range(1, len(rendered)):
            answer = head + rendered[:cut]
            ok, parsed, _ = validate(answer, _ANY)
            assert not ok, f"{shape}: accepted {parsed!r} at {cut}/{len(rendered)}\n{answer!r}"
