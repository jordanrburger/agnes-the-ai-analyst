"""Static contract: the retired experience preset has no Terraform surface.

`instance.experience` stopped being a knob once `redesign` became its only
legal value — the app ignores a configured value with a one-time startup
warning (see `tests/test_experience_preset.py`). The customer-instance module
used to accept a per-VM `experience` field, validate it against the app's
option set, and fold it into the first-boot `instance.yaml` seed; with nothing
left for the app to honor, that was an input an operator could set, see
applied, and get nothing from.

Removing the field is safe for existing callers: Terraform drops attributes
absent from an object type during type conversion, so a root that still
passes `experience = "redesign"` keeps planning cleanly — and the dropped
value was inert anyway.

Same read-the-template pattern as `test_startup_ui_layout_theme_toggle.py`.
"""

import re
from pathlib import Path

MODULE = Path("infra/modules/customer-instance")


def _object_type_blocks(body: str) -> list[str]:
    """Return the prod_instance + dev_instances object-type declarations."""
    blocks = []
    for var in ("prod_instance", "dev_instances"):
        m = re.search(rf'variable\s+"{var}"\s*\{{', body)
        assert m, f"variables.tf must declare {var}"
        depth, i = 1, m.end()
        while i < len(body) and depth:
            if body[i] == "{":
                depth += 1
            elif body[i] == "}":
                depth -= 1
            i += 1
        blocks.append(body[m.start() : i])
    return blocks


def test_neither_object_type_declares_the_experience_field():
    body = (MODULE / "variables.tf").read_text()
    for block in _object_type_blocks(body):
        assert not re.search(r"^\s*experience\s*=", block, re.MULTILINE), (
            "prod_instance / dev_instances must not declare `experience` — the app "
            "ignores the preset, so the field would be an input that does nothing"
        )


def test_no_validation_still_references_the_field():
    body = (MODULE / "variables.tf").read_text()
    assert not re.search(r"\.experience\b", body), (
        "a validation (or any expression) still reads `.experience` from an object type that no longer declares it"
    )


def test_main_tf_does_not_seed_experience():
    body = (MODULE / "main.tf").read_text()
    assert not re.search(r"inst\.experience", body), (
        "main.tf must not fold `inst.experience` into the first-boot instance.yaml seed"
    )


def test_tpl_never_writes_the_env_line():
    body = (MODULE / "startup-script.sh.tpl").read_text()
    assert "AGNES_INSTANCE_EXPERIENCE" not in body, (
        "startup-script.sh.tpl must not write AGNES_INSTANCE_EXPERIENCE — the "
        "app ignores the preset, and an always-wins env line would only mislead"
    )
