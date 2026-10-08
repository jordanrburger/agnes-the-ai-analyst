# data-app-builder

Built-in plugin carrying the data-app authoring kit, so it reaches every chat
sandbox (container and embedded engine) whether or not an Initial Workspace
Template override is registered. Listed only while hosted data apps are on.

## Contents

- `skills/agnes-data-apps-extras/` - Agnes-specific cadence for AI-authored
  apps. The `scaffolds/nodejs-dashboard/` starter lives inside the skill
  directory, so its location relative to `SKILL.md` is the same wherever the
  skill lands.
- `skills/dataapp-development/` - the general app-development skill, vendored
  from the upstream project.

## Vendored content

`skills/dataapp-development/` is copied unmodified from
`plugins/dataapp-developer/skills/dataapp-development/` of
https://github.com/keboola/ai-kit at commit
`794dbfb4adda74fcc9e3ca3f1df0468d86742ee0` (the upstream `TODO.md` is left
out). Upstream is MIT licensed; its licence text is in `LICENSE` next to this
file.

An instance that also registers the upstream marketplace gets a second skill
of the same name; the built-in copy wins and the duplicate is skipped.

To refresh: shallow-clone upstream into a temporary directory, replace the
skill directory with the new copy, update the commit above and keep `LICENSE`.
