"""Static contract for the per-instance auto-upgrade cadence override.

Pins the three-part infra contract (same pattern as
test_startup_studio_toggle.py) so a rename or dropped template argument
can't silently break the override:

* variables.tf declares upgrade_schedule on BOTH prod_instance and
  dev_instances, defaulting to the historical "*/5 * * * *" so no caller
  is affected unless they explicitly override;
* main.tf forwards each.value.upgrade_schedule into templatefile(...);
* startup-script.sh.tpl's cron install line is built from the templated
  value, not a hardcoded "*/5 * * * *" string.
"""

import re
from pathlib import Path

MODULE = Path("infra/modules/customer-instance")


def test_variables_tf_declares_upgrade_schedule_on_both_instance_types():
    body = (MODULE / "variables.tf").read_text()
    pattern = re.compile(r'upgrade_schedule\s*=\s*optional\(string,\s*"\*/5 \* \* \* \*"\)')
    occurrences = pattern.findall(body)
    assert len(occurrences) == 2, (
        f'expected upgrade_schedule = optional(string, "*/5 * * * *") on '
        f"BOTH prod_instance and dev_instances object types, found "
        f"{len(occurrences)} occurrence(s)"
    )


def test_main_tf_forwards_upgrade_schedule():
    body = (MODULE / "main.tf").read_text()
    assert re.search(r"upgrade_schedule\s*=\s*each\.value\.upgrade_schedule", body), (
        "main.tf must forward each.value.upgrade_schedule into the startup-script templatefile() call"
    )


def test_tpl_cron_line_uses_templated_schedule_not_hardcoded():
    body = (MODULE / "startup-script.sh.tpl").read_text()
    assert 'UPGRADE_SCHEDULE="${upgrade_schedule}"' in body, (
        "startup-script.sh.tpl must capture the templated upgrade_schedule "
        "value, matching the existing UPGRADE_MODE pattern"
    )
    assert 'CRON_LINE="$UPGRADE_SCHEDULE /usr/local/bin/agnes-auto-upgrade.sh' in body, (
        "the installed crontab line must be built from $UPGRADE_SCHEDULE, not a literal cadence string"
    )
    assert '"*/5 * * * * /usr/local/bin/agnes-auto-upgrade.sh' not in body, (
        "no hardcoded */5 cron line may remain once the variable is wired in"
    )


def test_variables_tf_declares_upgrade_max_defer_seconds_on_both_instance_types():
    body = (MODULE / "variables.tf").read_text()
    pattern = re.compile(r'upgrade_max_defer_seconds\s*=\s*optional\(string,\s*""\)')
    occurrences = pattern.findall(body)
    assert len(occurrences) == 2, (
        'expected upgrade_max_defer_seconds = optional(string, "") on BOTH '
        f"prod_instance and dev_instances object types, found {len(occurrences)} "
        "occurrence(s)"
    )


def test_variables_tf_validates_the_defer_cap_on_both_instance_types():
    """A cap the host script cannot parse must fail `terraform plan`, not boot.

    ``agnes-auto-upgrade.sh`` reads the value with a digits-only ``case`` and
    treats anything else as unset — which is the UNBOUNDED wait this field
    exists to cap. Without a validation block a typo (``"10m"``, ``"600 "``)
    would apply cleanly and silently restore the behaviour the operator was
    trying to bound, so the refusal belongs at plan time.
    """
    body = (MODULE / "variables.tf").read_text()
    prod_check = (
        'var.prod_instance.upgrade_max_defer_seconds == "" '
        '|| can(regex("^[0-9]+$", var.prod_instance.upgrade_max_defer_seconds))'
    )
    dev_check = (
        'i.upgrade_max_defer_seconds == "" '
        '|| can(regex("^[0-9]+$", i.upgrade_max_defer_seconds))'
    )
    assert prod_check in body, (
        "prod_instance needs an empty-or-digits validation on "
        f"upgrade_max_defer_seconds; expected the condition {prod_check!r}"
    )
    assert dev_check in body, (
        "dev_instances needs the same empty-or-digits validation, applied per "
        f"VM; expected the condition {dev_check!r}"
    )


def test_main_tf_forwards_upgrade_max_defer_seconds():
    body = (MODULE / "main.tf").read_text()
    assert re.search(
        r"upgrade_max_defer_seconds\s*=\s*each\.value\.upgrade_max_defer_seconds", body
    ), (
        "main.tf must forward each.value.upgrade_max_defer_seconds into the "
        "startup-script templatefile() call"
    )


def test_tpl_writes_the_defer_cap_env_line_only_when_set():
    body = (MODULE / "startup-script.sh.tpl").read_text()
    # Empty must write NO env line: agnes-auto-upgrade.sh reads the key back
    # with _env_get and treats absent as "defer without a bound", which is
    # the behavior every existing instance has today. A line unconditionally
    # rendered as `AGNES_UPGRADE_MAX_DEFER_SECONDS=` would read as the same
    # empty string, but the guard below keeps the .env honest rather than
    # relying on that coincidence.
    assert '%{ if upgrade_max_defer_seconds != "" ~}' in body, (
        "the defer-cap env line must be guarded on a non-empty value, so an "
        "instance that never sets it keeps a byte-identical .env"
    )
    assert "AGNES_UPGRADE_MAX_DEFER_SECONDS=${upgrade_max_defer_seconds}" in body, (
        "startup-script.sh.tpl must write the templated cap as "
        "AGNES_UPGRADE_MAX_DEFER_SECONDS, the key agnes-auto-upgrade.sh reads"
    )
