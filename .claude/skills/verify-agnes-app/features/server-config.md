# Server configuration

An admin changes an instance setting in `/admin/server-config`; a live
setting takes effect without a restart and the change is recorded in the
history with who made it.

## Sub-features

- `config-save-live` saves a setting whose effect is `live`.
- `config-history` lists the change with the before and after value.
- `config-export` exports the overlay as YAML.

## How to get to it (user POV)

- `/admin/server-config` in the browser.
- `agnes admin config export` / `agnes admin config apply <file>` in a
  terminal.
- `POST /api/admin/server-config` with a per-section patch.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. The overlay starts empty (`cli admin config export` prints
  `{}`).

- **Save.** `curl -X POST http://127.0.0.1:9100/api/admin/server-config -H
  'Content-Type: application/json' -d '{"sections":{"instance":{"subtitle":"Verify run"}}}'`.
  `"status":"ok"`, `"restart_required":false`,
  `"sections_effect":{"instance":"live"}`.
- **History.** `curl http://127.0.0.1:9100/api/admin/server-config/history`.
  The first entry reads `Tagline: not set → Verify run`, key
  `instance.subtitle`.
- **Export.** `cli admin config export`. The YAML holds `subtitle: Verify run`.
- **Page.** Navigate to `http://127.0.0.1:9100/admin/server-config`; `find
  "Verify run"` returns `link "Tagline: not set → Verify run"` (recent
  changes), pointing at `/admin/server-config/look#setting-instance-subtitle`.
- **Side effect.** `<run dir>/state/data/state/instance.yaml` holds
  `instance: subtitle: Verify run`.

## Gotchas

- Sections under `auth.*` and `server.*` are danger-zone: the save is refused
  unless `"confirm_danger": true`. Do not touch `server.public_url` — launch
  wrote it and the artifacts reader needs it.
- Launch writes the base `instance.yaml` into `CONFIG_DIR`; admin saves land
  in the overlay at `<run dir>/state/data/state/instance.yaml`. Read the
  overlay, not the base file, as the side-effect proof.
