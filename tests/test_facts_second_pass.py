from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from connectors.sharepoint.facts_extraction import _DocResult, _Extractor, _Work
from connectors.sharepoint.facts_second_pass import PURPOSE, SecondPass, SpendCap, call_usd, merge

TEXT = (
    "# Spec sheet for the Ridge Pack\n\n"
    "The Ridge Pack is made of these materials.\n\n"
    "| Product | Material |\n"
    "| --- | --- |\n"
    "| Ridge Pack | Waxed Canvas |\n"
    "| Ridge Pack | Silicone Coating |\n\n"
    "The Harbour store is in the North region.\n\n"
    "Harbour sold $6.1M in fiscal 2022.\n"
)
HOLDERS = {"product": ("list price usd List price in USD",), "material": ("name",), "store": ("name", "region")}


class FakeClient:
    def __init__(self, reply: str, stop_reason: str = "end_turn") -> None:
        self.reply = reply
        self.stop_reason = stop_reason
        self.requests: list[dict[str, Any]] = []
        self.messages = self

    def create(self, **request: Any) -> Any:
        self.requests.append(request)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply)],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=200),
            stop_reason=self.stop_reason,
            model=request["model"],
        )


def _extractor(reply: str) -> tuple[_Extractor, FakeClient]:
    client = FakeClient(reply)
    return _Extractor(system_prompt="rules", model="claude-haiku-5-5", client=client), client


@pytest.fixture
def llm_records(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    records: list[Any] = []
    monkeypatch.setattr("src.observability.llm_tracing.record_call", records.append)
    return records


def _result() -> _DocResult:
    work = _Work(
        file_id="f1",
        doc_id="d1",
        collection_id="c1",
        filename="ridge.md",
        path="ridge.md",
        sha256="x",
        mapping={},
        chunk_texts=[TEXT],
        user_message="",
        sent_chars=len(TEXT),
    )
    nodes = [
        {
            "id": "product:ridge-pack",
            "type": "product",
            "attrs": {},
            "evidence": [{"quote": "Ridge Pack | Waxed Canvas"}],
        },
        {"id": "material:waxed-canvas", "type": "material", "attrs": {}, "evidence": [{"quote": "Waxed Canvas"}]},
        {
            "id": "store:harbour",
            "type": "store",
            "attrs": {"name": "Harbour"},
            "evidence": [{"quote": "The Harbour store is in the North region."}],
        },
    ]
    return _DocResult(
        work=work, nodes=nodes, edges=[], dropped=0, retried=False, repaired=0, parse_errors=0, seconds=0.0
    )


def _second(cap: float = 1.0) -> SecondPass:
    return SecondPass(model="claude-haiku-5-5", system_prompt="rules", holders=HOLDERS, cap=SpendCap(cap))


def test_flagged_rows_get_one_call_and_only_verbatim_facts_are_kept(llm_records: list[Any]) -> None:
    reply = (
        "NODES\nEDGES\n"
        '{"src": "product:ridge-pack", "type": "made_of", "dst": "material:waxed-canvas", "attrs": {}, '
        '"evidence": [{"quote": "Ridge Pack | Waxed Canvas"}]}\n'
        '{"src": "product:ridge-pack", "type": "made_of", "dst": "material:cotton", "attrs": {}, '
        '"evidence": [{"quote": "Ridge Pack | Cotton Duck"}]}\n'
    )
    extractor, client = _extractor(reply)
    result = _result()
    state = _second().run(extractor, result)
    assert len(client.requests) == 1
    assert [(r.workload, r.purpose, r.subject_id) for r in llm_records] == [("extraction", PURPOSE, "f1")]
    message = client.requests[0]["messages"][0]["content"]
    assert "| Product | Material |" in message and "| Ridge Pack | Silicone Coating |" in message
    assert '"id": "product:ridge-pack"' in message
    assert [e["dst"] for e in result.edges] == ["material:waxed-canvas"]
    assert state["status"] == "done" and state["edges_added"] == 1 and state["quotes_dropped"] == 1
    assert state["cost_usd"] > 0


def test_an_amount_no_quoting_type_can_hold_is_a_gap_candidate_not_a_call() -> None:
    state = _second().prepare(_result()).state
    assert [(g["kind"], g["types"]) for g in state["gap_candidates"]] == [("amount", ["store"])]
    assert state["units"] == 2


def test_a_document_whose_output_ceiling_would_pass_the_cap_is_skipped_without_a_call() -> None:
    extractor, client = _extractor("NODES\nEDGES\n")
    result = _result()
    estimate = _second().prepare(result).estimate_usd
    state = _second(cap=estimate * 2).run(extractor, result)
    assert state["status"] == "skipped_cap" and not client.requests
    assert len(result.nodes) == 3


def test_merge_keeps_first_pass_facts_that_share_an_identity() -> None:
    kept = [
        {"src": "supplier:a", "type": "supplies", "dst": "material:b", "attrs": {"cost_usd": 861000, "year": 2023}},
        {"src": "supplier:a", "type": "supplies", "dst": "material:b", "attrs": {"cost_usd": 875000, "year": 2024}},
    ]
    added = [
        {"src": "supplier:a", "type": "supplies", "dst": "material:b", "attrs": {"cost_usd": 900000, "year": 2025}}
    ]
    merged, new, enriched = merge(kept, added)
    assert [e["attrs"]["year"] for e in merged] == [2023, 2024, 2025]
    assert (new, enriched) == (1, 0)
    two_years = [{**added[0], "attrs": {"cost_usd": 910000, "year": 2026}}, *added]
    merged, new, _ = merge([], two_years)
    assert [e["attrs"]["year"] for e in merged] == [2026, 2025] and new == 2


def test_a_long_table_is_split_into_calls_and_rows_left_unsent_are_recorded(llm_records: list[Any]) -> None:
    rows = "".join(f"| Pack {n} | Fabric {n} |\n" for n in range(45))
    text = f"# Materials\n\n| Product | Material |\n| --- | --- |\n{rows}"
    work = _Work(
        file_id="f2",
        doc_id="d2",
        collection_id="c1",
        filename="long.md",
        path="long.md",
        sha256="y",
        mapping={},
        chunk_texts=[text],
        user_message="",
        sent_chars=len(text),
    )
    result = _DocResult(
        work=work, nodes=[], edges=[], dropped=0, retried=False, repaired=0, parse_errors=0, seconds=0.0
    )
    prepared = _second().prepare(result)
    assert [len(call.units) for call in prepared.calls] == [31, 14]
    assert all("| Product | Material |" in call.message for call in prepared.calls)
    extractor, client = _extractor("NODES\nEDGES\n")
    ceiling = call_usd("claude-haiku-5-5", prepared.calls[0].input_ceiling, extractor.max_output_tokens)
    state = _second(cap=ceiling).run(extractor, result)
    assert len(client.requests) == 1
    assert state["status"] == "done" and state["calls"] == 2 and state["calls_done"] == 1
    assert [u["reason"] for u in state["unsent"]] == ["skipped_cap"] * 14
    cut = (
        "NODES\n"
        '{"id": "product:pack-0", "type": "product", "attrs": {}, "evidence": [{"quote": "| Pack 0 | Fabric 0 |"}]}\n'
        '{"id": "product:pack-1", "type": "pro'
    )
    client = FakeClient(cut, stop_reason="max_tokens")
    truncated = _second().run(_Extractor(system_prompt="rules", model="claude-haiku-5-5", client=client), result)
    reasons = [u["reason"] for u in truncated["unsent"]]
    assert truncated["truncated"] and truncated["units_sent"] == 1
    assert reasons == ["truncated"] * 44


def test_an_amount_in_any_currency_is_routed_by_the_attribute_type_not_its_language() -> None:
    from connectors.sharepoint.facts_coverage import coverage_manifest
    from connectors.sharepoint.facts_second_pass import attribute_holders, plan_units

    def gaps(field: str, datatype: str) -> int:
        models = [
            {
                "model": {
                    "datasets": [
                        {
                            "name": "store",
                            "source": "ontology_node_type:store",
                            "fields": [{"name": field, "description": "", "datatype": datatype}],
                        }
                    ]
                }
            }
        ]
        text = "Obchod Praha má cenu 450 000 Kč."
        nodes = [
            {"id": "store:praha", "type": "store", "attrs": {"name": "Praha"}, "evidence": [{"quote": "Obchod Praha"}]}
        ]
        plan = plan_units(text, coverage_manifest(text, nodes, []), nodes, attribute_holders(models))
        return len(plan.gaps)

    assert gaps("poznamka", "CURRENCY") == 0
    assert gaps("poznamka", "STRING") == 1
    assert gaps("country", "STRING") == 1
    assert gaps("totalEUR", "NUMBER") == 0
    assert gaps("EURTotal", "NUMBER") == 0

    relationship = {
        "name": "sells",
        "from": "store",
        "to": "product",
        "custom_extensions": [
            {"vendor_name": "AGNES", "data": {"edge_attrs": {"cena": {"type": "currency", "description": ""}}}}
        ],
    }
    holders = attribute_holders([{"model": {"relationships": [relationship]}}])
    assert sorted(holders) == ["product", "store"] and "currency" in holders["store"][0]
