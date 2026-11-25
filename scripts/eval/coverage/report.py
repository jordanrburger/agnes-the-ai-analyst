from __future__ import annotations

from collections.abc import Mapping
from typing import Any

METRIC_NAMES = {
    "fact": "Fact recall",
    "attr": "Attribute recall",
    "edge": "Edge recall",
    "entity": "Entity recall (mention)",
    "entity_exists": "Entity exists for the reader",
    "split": "Split rate (B-cubed)",
}


def _points(value: float) -> str:
    return f"{value * 100:+.2f}"


def validation_markdown(body: Mapping[str, Any]) -> str:
    lines = [
        "# Coverage estimator validation on Test B",
        "",
        f"Lock `{body['lock']}` ({body['lock_sha256'][:12]}), seed {body['seed']}, {body['draws']} draws per cell. "
        f"Take-all rule {dict(body['take_all_rule'])} puts {body['take_all_documents']} documents in the take-all "
        "stratum. Bias and the ± half-width are in points; coverage is the share of draws whose 95% interval "
        "(Korn–Graubard at effective n) holds the true value. The Wald column is the plain linearised interval.",
        "",
        "## Sampling estimators",
        "",
        "| Design | Docs | Reader | Metric | Truth | Bias | ± | Coverage | Wald coverage |",
        "|---|---:|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in body["sampling"]:
        for metric, cell in row["metrics"].items():
            lines.append(
                f"| {row['design']} | {row['documents']} | {row['reader']} | {METRIC_NAMES.get(metric, metric)} | "
                f"{cell['truth']:.4f} | {_points(cell['bias'])} | {cell['half_width'] * 100:.2f} | "
                f"{cell['coverage']:.3f} | {cell['wald_coverage']:.3f} |"
            )
    lines += [
        "",
        f"## Two-phase labeller correction (fact recall, admin, {body['two_phase_design_documents']} documents)",
        "",
        "| A misses (extractor found / missed) | B misses | A-only bias | A-only coverage | Corrected bias | "
        "Corrected sd | Corrected coverage | A–B agreement |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in body["two_phase"]:
        a = row["labeller_a_misses"]
        lines.append(
            f"| {a['extractor_found']:.0%} / {a['extractor_missed']:.0%} | {row['labeller_b_misses']:.0%} | "
            f"{_points(row['a_only_bias'])} | {row['a_only_coverage']:.3f} | {_points(row['corrected_bias'])} | "
            f"{row['corrected_sd'] * 100:.2f} | {row['corrected_coverage']:.3f} | {row['positive_agreement']:.3f} |"
        )
    lines += [
        "",
        "## False merges from pair checks (synthetic merges on the stage1r graph)",
        "",
        "| Nodes merged | Pair checks | True rate | Mean estimate | Bias | Mean 95% upper bound | Bound holds |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in body["false_merges"]:
        lines.append(
            f"| {row['merges']} | {row['checks']} | {row['truth']:.5f} | {row['mean_estimate']:.5f} | "
            f"{row['bias'] * 100:+.3f} | {row['mean_upper']:.5f} | {row['upper_holds']:.3f} |"
        )
    return "\n".join(lines) + "\n"
