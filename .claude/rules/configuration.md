---
paths: ["app/instance_config.py", "app/api/admin.py", "app/switches.py", "app/secrets*.py", "app/datasource_secrets.py", "config/**", "src/repositories/secrets_vault*.py", "app/*config*.py", "app/**/*config*.py", "src/*config*.py", "src/**/*config*.py"]
---

# Configuration and secrets

A new value must be changeable by an admin on a running instance, with no
restart and no deploy. Existing code here mixes in older layers; it is not the
pattern to copy.

1. Read a setting with `get_value("section", "key", default=...)` from
   `app/instance_config.py` inside the function that uses it, on every call —
   never at import, in a module constant, in `create_app()` or behind
   `lru_cache`, which makes it restart-bound. Check: review.
2. Declare every new key in `_KNOWN_FIELDS` in `app/api/admin.py`, because
   `/admin/server-config` renders only declared keys and the declared kind stops
   a number or boolean named `*token*`/`*secret*`/`*key*` being masked. A new section
   also goes into `_STATIC_EDITABLE_SECTIONS` and `_SECTION_BASELINE_EFFECT`.
   Check: the `_UNCLASSIFIED_SECTIONS` assert fails the import; a missing
   `_KNOWN_FIELDS` entry is review.
3. Make an on/off/mode knob a `Switch` in `SWITCHES` (`app/switches.py`), read
   with `switch_value()`, `editable` stated explicitly, `env_var=""`, and a
   user-visible feature defaulting off. Check: `tests/test_switches.py`.
4. Store a secret as a `system_secrets` vault row `<feature>/<name>`, read with
   `system_secrets_repo().get(...)` on every call; `None` means the feature is
   off and fails clean. Set it through a write-only admin endpoint (`PUT`,
   `DELETE`, presence-only `GET`, `require_admin`, audited via `log_safe`, value
   never returned or audited). Check: review.
5. Give a new value no environment source: no `os.environ`/`os.getenv`, no
   `os.environ.get(X) or get_value(...)` pair, no `${VAR}`, no `*_env` field, no
   Terraform variable or Secret Manager entry, and do not route it through
   `app.secrets.persist_overlay_token`. Only the tier-0 list in the doc below
   is exempt. Check: review.
6. Leave an existing value's sources as they are: touching it obliges no
   migration, but it gains no second source. The exception is a fix that
   would have an operator set the value's environment variable or change
   infrastructure (Terraform, startup script, `.env`) for an instance: make
   the value an admin setting instead, declared in `_KNOWN_FIELDS` and read
   on every call, and keep the variable as a legacy source merged with it.
   Check: review.

Full detail: `docs/CONFIGURATION.md` → *Adding a configuration value or
secret*, and `docs/feature-flags.md`.
