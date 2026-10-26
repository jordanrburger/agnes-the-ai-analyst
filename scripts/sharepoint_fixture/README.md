# SharePoint ACL fixture

Builds the synthetic document-access fixture on a SharePoint **test** tenant and
records it in a manifest. The fixture is the oracle behind the SharePoint
profile of the leak matrix (`config/leak-matrix.sharepoint.example.yaml`,
[`docs/leak-matrix.md`](../../docs/leak-matrix.md)).

## What it creates

Under one root folder of a document library: folders `A/`, `B/`, `C/` and eight
synthetic files with fictional entities, one reference code per file.

| Path | Permissions |
|---|---|
| `A/a-notes.docx`, `A/move-me.docx`, `A/people-link.docx` | inherited from the site |
| `A/unique.xlsx` | unique: persona `p-direct` only |
| `B/` (`b-deal.docx`, `only-kelvenna.docx`) | inheritance broken: security group `G-proj` only |
| `B/linked.docx` | `G-proj` plus an organization sharing link |
| `C/c-notes.docx` | inherited from the site |

## Tenant guard

Every command needs `--tenant <tenant id>` and `--manifest <path>`. The command
refuses when the manifest already records another tenant. `apply` additionally
refuses unless the Graph token it obtains and the signed-in `m365` CLI both
belong to `--tenant`. No tenant, site or user name is stored in this directory:
they come from arguments, the manifest and the environment.

## Prerequisites

- The `m365` CLI signed in to the test tenant with rights to manage the site.
- An app registration in the test tenant that may create folders and upload
  files. Its client id and secret are read from the environment variables named
  by `--client-id-env` and `--client-secret-env` (defaults
  `SP_FIXTURE_CLIENT_ID`, `SP_FIXTURE_CLIENT_SECRET`).
- Eight users `e2e-p-<persona>@<persona-domain>` for the personas `full`,
  `a-only`, `direct`, `link`, `none`, `admin`, `nosso`, `disabled`. `full`,
  `a-only` and `disabled` belong to the site Members group.

## Usage

```bash
python -m scripts.sharepoint_fixture --tenant <tenant-id> --manifest <manifest.json> \
    generate --out <content-dir>

python -m scripts.sharepoint_fixture --tenant <tenant-id> --manifest <manifest.json> \
    apply --site-host <host> --site-path /sites/<site> --persona-domain <domain>

python -m scripts.sharepoint_fixture --tenant <tenant-id> --manifest <manifest.json> status
```

`generate` writes the files and a manifest with the tenant id and a run id (the
reference codes embed it). `apply` is safe to repeat: existing folders are kept
and files are overwritten in place. A new Entra principal can take about a
minute to be accepted by SharePoint; `apply` waits and retries.
