# Storing files from a hosted app - app-owned files

A hosted app can keep uploaded files (the images of a content app, a PDF a
user attaches, a CSV export) in an object store Agnes manages for it. Files
belong to the app, are removed with it, and are served back by the app's own
address behind the same access check as the app itself. Use this instead of
writing to the container disk (recreated on every sleep and deploy) and
instead of embedding bytes in an app-owned table.

## Is it switched on

An admin must have set `data_apps.object_store.bucket` (and, unless the server
uses ambient credentials, the access key pair) on the instance. Without it every
call answers `503 data_app_files_unavailable` with a `reason`; tell the user to
ask an admin, do not retry. A Postgres-backed instance is required (`501
requires_postgres_backend` otherwise).

## The three helpers

All live in `server/agnesQuery.ts` and run as the app (its injected
`AGNES_TOKEN`), also in viewer data-identity mode.

```typescript
import { uploadFile, listFiles, fileRef } from "./agnesQuery.js";

const saved = await uploadFile("posts/42/cover.png", pngBuffer, "image/png");
const all = await listFiles("posts/42");
const src = fileRef(saved.path);
```

- `uploadFile(path, bytes, contentType)` uploads or overwrites; calling it again
  with the same path replaces the file (idempotent). Answers the stored
  metadata and `created`.
- `listFiles(prefix?)` lists the app's files, optionally under a folder.
- `fileRef(path)` is the app-relative reference `_files/<path>`.

There is no delete helper: the app's own token may not delete. The app owner or an
Admin removes a file with `agnes app files rm <slug> <path>`.

## Path and type rules

- `path` is relative, up to 16 `/`-separated segments of letters, digits and
  `._-`, no segment starting with a dot, 255 characters at most. Anything else is
  `422 invalid_path`.
- Allowed types: PNG, JPEG, GIF, WebP, AVIF, ICO, SVG, PDF, plain text, CSV,
  Markdown and JSON. The extension must match the type (`.png` for
  `image/png`, `.jpg`/`.jpeg` for `image/jpeg`, ...) and the bytes must really be
  that type, else `422 content_type_mismatch`. Anything else, HTML and JavaScript
  included, is `415 content_type_not_allowed`.
- Limits (`data_apps.files_*`): 10 MiB per file (`413 file_too_large`), 1000
  files and 1 GiB per app (`413 files_quota_exceeded`).

## Referencing a file in the page

The app serves a stored file at `<app root>/_files/<path>`. Reference it
relative to the app root, never as an absolute `/_files/...`:

- path-prefix hosting (`/apps/<slug>/`): the page lives under a prefix, so build
  the URL from the `X-Forwarded-Prefix` header the proxy sends (the baked nginx
  passes it through to the Node server), giving `/apps/<slug>/_files/<path>`;
- subdomain hosting: the same code gives `/_files/<path>`.

Use the `url` field of the upload answer when the app needs a link outside its
pages. Requests need no credential of your own: the browser sends the viewer's
session, and Agnes applies the same access rule as for the app. The files are
served without waking a sleeping container.

What the browser receives: raster images render inline; SVG, PDF, text, CSV and
JSON are sent as downloads (`Content-Disposition: attachment`) and always with
`Content-Security-Policy: sandbox` and `X-Content-Type-Options: nosniff`. An SVG
used in an `<img>` tag still renders; it will not run scripts and cannot be opened
as a page. Responses carry an `ETag`, so a revalidating browser gets `304`.

## Errors

| Code | When |
|---|---|
| `invalid_path` | the path breaks the rules above |
| `content_type_not_allowed` | the type is not on the allowlist (415) |
| `content_type_mismatch` | extension or bytes disagree with the type (422) |
| `empty_file` | zero-byte body |
| `file_too_large` | over `data_apps.files_max_file_bytes` (413) |
| `files_quota_exceeded` | file count or total bytes cap (413, `quota: files|bytes`) |
| `data_app_files_unavailable` | no bucket configured or credentials unusable (503) |
| `object_store_error` | the bucket refused the write; the previous file is intact (502) |

## CLI and MCP equivalents

| `agnesQuery.ts` | CLI | MCP |
|---|---|---|
| `listFiles(prefix)` | `agnes app files ls <slug> [prefix]` | `data_app_files_list(slug, prefix, limit)` |
| `uploadFile(path, bytes, type)` | `agnes app files put <slug> <file> --as <path>` | `data_app_file_put(slug, path, content_base64, content_type)` (2 MiB cap) |
| - (owner/Admin only) | `agnes app files rm <slug> <path>` | `data_app_file_delete(slug, path)` |
