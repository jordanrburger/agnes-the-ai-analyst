"""The `instance.experience` preset (spec 2026-08-07-default-chrome-ux-parity;
`classic` retired in the Wave 0 legacy-retirement — see `app/switches.py`).

`redesign` is now the only option and the default; per-knob env/yaml still
wins over the preset-implied default for `theme` and `stack_auto_membership`
(resolution order unchanged: `env(knob) > yaml(knob) > preset-implied default
> built-in default`). `ui_layout` is the one exception: Wave 0 (2026-08) also
hard-wired the rail chrome, so `get_ui_layout()` always returns `"rail"` —
no knob, preset, or default can produce anything else (see
`app/instance_config.py::get_ui_layout`). An absent `experience` value, or
any invalid one (including the retired `classic`), resolves to `redesign`
via `on_invalid="default"`.
"""

from __future__ import annotations

import pytest

import app.instance_config as ic


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "AGNES_INSTANCE_EXPERIENCE",
        "AGNES_UI_LAYOUT",
        "AGNES_INSTANCE_THEME",
        "AGNES_STACK_AUTO_MEMBERSHIP",
        "AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)


class TestRetirementWarningContract:
    """A leftover value warns only when it asks for something the app no
    longer does. `redesign` asks for exactly what always happens, so a VM
    whose overlay still carries the old Terraform seed stays quiet; the old
    `classic`, or a typo, warns."""

    @staticmethod
    def _record_warnings(monkeypatch) -> list[str]:
        seen: list[str] = []
        monkeypatch.setattr(ic, "_warn_once", lambda key, message: seen.append(key))
        return seen

    def test_leftover_redesign_is_ignored_silently(self, monkeypatch):
        seen = self._record_warnings(monkeypatch)
        monkeypatch.setenv("AGNES_INSTANCE_EXPERIENCE", "redesign")
        assert ic.get_experience() == "redesign"
        assert seen == []

    def test_a_value_asking_for_something_else_warns(self, monkeypatch):
        seen = self._record_warnings(monkeypatch)
        monkeypatch.setenv("AGNES_INSTANCE_EXPERIENCE", "classic")
        assert ic.get_experience() == "redesign"
        assert seen == ["experience"]


class TestStackAutoMembershipFlag:
    def test_registered_in_the_flag_registry(self):
        by_name = {f.name: f for f in ic.FEATURE_FLAGS}
        flag = by_name["stack_auto_membership"]
        assert flag.config_keys == ("features", "stack_auto_membership")
        assert flag.env_var == "AGNES_STACK_AUTO_MEMBERSHIP"
        assert flag.default is False
        assert flag.description


# ---------------------------------------------------------------------------
# The editable-field registry must never render a default the runtime ignores
# ---------------------------------------------------------------------------


def test_the_preset_is_no_longer_an_operator_switch():
    """`instance.experience` is not offered anywhere any more: no switch
    registry entry, no `/admin/server-config` field, no flag-inventory row.

    It used to be all three, and the panel had to resolve its default at
    request time so a routine "Save section" could not persist a value the
    runtime ignored (Devin Review on #1199). A knob with exactly one legal
    value cannot have that bug — or any other — so it stopped being a knob;
    the resolver below is all that is left.
    """
    import app.instance_config as ic
    from app.api.admin import _known_fields_resolved

    assert "experience" not in {f.name for f in ic.FEATURE_FLAGS}
    assert "experience" not in _known_fields_resolved()["instance"]


# `test_every_preset_coupled_knob_in_the_registry_is_resolved` removed: it
# looped `for preset in ("classic", "redesign")`, setting
# `AGNES_INSTANCE_EXPERIENCE` to each and asserting the resolved panel
# defaults *differ* between them. With `classic` retired, setting the env var
# to "classic" is no longer a distinct valid state — `on_invalid="default"`
# resolves it to "redesign" too, so both loop iterations now produce the same
# values and the differ-assertion (`seen["classic"][key] != seen["redesign"][key]`)
# fails by construction, not because of a real regression. The coupling table
# itself (theme -> paper, ui_layout -> rail, stack_auto_membership -> True)
# is still exercised by `test_default_experience_is_the_redesign_world` above
# and by `test_redesign_preset_flips_the_defaults` below.


class TestRetiredKnobsWarnAtBoot:
    """CONFIGURATION.md, instance.yaml.example and the design-system reference
    all promise "a one-time startup warning" for a configured `ui_layout`.

    `_warn_once` fires on the FIRST call to the resolver, which — without a
    deliberate warm — was whatever request happened to render a page first. The
    warning then landed minutes into the log interleaved with traffic, or never
    at all on an instance nobody opened, while three documents told the operator
    to look at boot. `create_app()` calls the resolvers so the promise holds.

    Both retired knobs warn. `experience` did not at first: `classic` resolved
    to `redesign` silently, which is right for BOOTING an old instance.yaml but
    left the operator with no signal anywhere that the line had stopped meaning
    anything.
    """

    def test_retired_knobs_warn_during_create_app(self, monkeypatch, tmp_path):
        monkeypatch.setenv("AGNES_UI_LAYOUT", "topnav")
        monkeypatch.setenv("AGNES_INSTANCE_EXPERIENCE", "classic")
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
        for d in ("state", "analytics", "extracts"):
            (tmp_path / d).mkdir(exist_ok=True)

        ic._warned_once_keys.clear()
        seen: list[tuple[str, str]] = []
        real = ic._warn_once
        monkeypatch.setattr(ic, "_warn_once", lambda k, m: (seen.append((k, m)), real(k, m))[1])

        from src.db import close_system_db

        close_system_db()
        from app.main import create_app

        create_app()
        close_system_db()

        keys = {k for k, _ in seen}
        assert "ui_layout" in keys, f"no boot warning for the retired ui_layout; saw {seen}"
        assert "experience" in keys, (
            f"no boot warning for the retired experience preset — `classic` resolves to "
            f"`redesign` silently, so without this the operator gets no signal at all; saw {seen}"
        )
