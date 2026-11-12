# Apps: My labels, the same private labels Artifacts have

**Date:** 2026-10-30
**Status:** agreed with the product owner as the first step of "apps match artifacts where it makes sense"
**Issue:** #6053 (related: #5322, apps in Artifacts)

## Why

Artifacts and Apps share one list, but only pages can be labelled. A person who keeps many items in order with My labels cannot file their apps under the same folders, and the label filter hides every app.

## What

An App gets the same private labels an Artifact has, with the same rules and the same words. Nothing else about an App changes.

- A label is private to the person who set it. Nobody else sees it, the owner included.
- Shape is the artifact rule: trimmed, lower-cased, 1-40 characters, at most 20 per app per person.
- Anyone who can view an app can label it. Labelling is not editing: a viewer may do it.
- A label on an app and a label on a page are the same folder: the Artifacts list's My labels counts both, and picking a label shows pages and apps carrying it.
- Surfaces: REST `PUT /api/data-apps/{slug}/labels` and `GET /api/data-apps/labels`, `my_labels` on a listed app, `?label=` on `GET /api/data-apps`; CLI `agnes app label`, `agnes app labels`, `agnes app list --label`; MCP `data_app_label` and `label` on `data_apps_list`; the Artifacts list (label chips on app rows, the label bar action on ticked apps, the sidebar counts, the filter).
- Postgres-only `data_app_user_tags`, deleted with the app or the account.
- Gated by the rollout switch `data_app_labels` (`features.data_app_labels_enabled`, default off). Off: the routes answer 404 `data_app_labels_disabled`, listed apps carry no `my_labels`, the Artifacts list offers no app labels.

## Not in this change

Public tags (version keywords) on apps, summaries, watches, comments, trash, access requests. They are separate steps in the apps and artifacts parity list.
