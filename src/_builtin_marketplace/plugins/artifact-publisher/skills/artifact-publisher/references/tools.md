# Artifacts operations: MCP tool, CLI command, REST route

Every operation, on all three surfaces. REST routes are relative to the
main Agnes origin (`$AGNES`) and take `Authorization: Bearer <personal
access token>`. MCP tools and `agnes artifact` commands accept an artifact
id, share id or reader link as `ID` (except where noted). REST `{id}` must
be the artifact id: resolve a share id first with
`GET /api/artifacts/by-share/{share_id}`. Parameter spellings differ per surface:
check `tool_docs("<tool>")` or `agnes <command> --help` before a call you
have not made before.

## Publish and read

| MCP tool | CLI | REST | Who |
|---|---|---|---|
| `artifact_create` | `agnes artifact create --html F [--markdown-source F] \| --markdown F [--mode M --remote]` | `POST /api/artifacts` | any signed-in user |
| `artifact_update` | `agnes artifact update ID --base-version N --html F ...` | `POST /api/artifacts/{id}/versions` | Editors, or permitted agent content grant plus current read |
| `artifact_get` | `agnes artifact show ID` | `GET /api/artifacts/{id}` | readers |
| `artifact_edit` | `agnes artifact edit ID --base-version N [--from-version M] --old TEXT --new TEXT [--span ID --span-new TEXT] [--ops-file F] [--title T] [--summary S] [--keywords K] [--idempotency-key KEY]` | `POST /api/artifacts/{id}/edits`, body `{base_version, from_version?, ops: [{op: "replace_text", old or span, new} or {op: "set_meta", title?, summary?, keywords?}], idempotency_key, note?}`; answers a server `receipt` whose `summary` is quoted as it is, then render the published version | Editors, or permitted agent content grant plus current read; HTML versions only (a Markdown artifact takes only `to: "working_copy"` with `replace_text` and `old`, on one line outside code, links and math), only while artifact edits are turned on; `to: "working_copy"` (CLI `--to working-copy`) edits the caller's private working copy and publishes nothing; read its text with `artifact_outline working_copy=true` (CLI `outline --working-copy`) |
| `artifact_outline(artifact_id=ID, version=N?, cursor=C?, limit=200)` (the head version when left out) | `agnes artifact outline ID [--version N] [--cursor C] [--limit N] [--json]` (the head version when left out) | `GET /api/artifacts/{id}/versions/{n}/outline?limit=200&cursor=C`; spans in `data` with `path`, `heading`, `duplicates`, `occurrence`, `section_id` (null unless you may read the source and the headings line up with the section map) and, for repeated text, `before`/`after`; continue with `next_cursor` while `has_more` | readers; HTML versions only |
| `artifact_part_read` | `agnes artifact part ID --version N --part design\|behaviour\|content\|data\|manifest [--name DATASET] [--working-copy]` | `GET /api/artifacts/{id}/versions/{n}/parts/{part}?name=&working_copy=` | readers; composed versions only (see `composed.md`); `working_copy` reads your own working copy |
| `artifact_lock` | `agnes artifact lock ID [--unlock]` | `PUT /api/artifacts/{id}/look-lock`, body `{locked}` | the owner; composed artifacts only |
| `artifact_working_copy_get` | `agnes artifact working-copy show ID` | `GET /api/artifacts/{id}/working-copy` | the person who holds the copy, manage access; needs the Agnes panel switch |
| `artifact_working_copy_publish` | `agnes artifact working-copy publish ID --expected-revision N [--overwrite] [--working-copy-id ID]` | `POST /api/artifacts/{id}/working-copy/publish` | only on the person's request; `working_copy_stale` means a newer version exists |
| `artifact_working_copy_discard` | `agnes artifact working-copy discard ID` | `DELETE /api/artifacts/{id}/working-copy` | only on the person's request |
| `artifact_working_copy_restore` | `agnes artifact working-copy restore ID --revision R --expected-revision N` | `POST /api/artifacts/{id}/working-copy/restore` | the person who holds the copy |
| `artifact_render` | `agnes render ID [--version N] [--viewport desktop --viewport phone] [--trace [--selector CSS]] [--out DIR]` or `agnes render URL --url` | `POST /api/render-jobs` then `GET /api/render-jobs/{id}` | readers of the artifact; a URL only within the instance's sandbox egress rules; only while rendering is turned on |
| `artifact_list` | `agnes artifact list [QUERY]` | `GET /api/artifacts` | anyone |
| `artifact_versions` | `agnes artifact versions ID` / `show ID --version N` | `GET /api/artifacts/{id}/versions[/{n}]` | readers |
| `artifact_diff` | `agnes artifact diff ID A..B [--format unified\|json\|html]` | `GET /api/artifacts/{id}/diff/{a}..{b}?fmt=` | readers |
| `artifact_version_delete` | `agnes artifact delete-version ID N` | `DELETE /api/artifacts/{id}/versions/{n}` | Editors |
| `artifact_pin_head` | `agnes artifact head ID N\|latest` | `PUT /api/artifacts/{id}/head` | Editors |
| `artifact_set_summary` | `agnes artifact summary ID --set TEXT --keywords a,b` | `PATCH /api/artifacts/{id}/versions/{n}/summary` | the version's author, Editors |
| `artifact_suggest_summary` | `agnes artifact summary ID --suggest [--apply]` | `POST /api/artifacts/{id}/versions/{n}/summary/suggest` | the version's author, Editors |
| `artifact_tag` / `artifact_tag_list` | `agnes artifact tag ID --add T` / `agnes artifact tags` | `PUT /api/artifacts/{id}/tags` / `GET /api/artifacts/tags` | you (tags are private) |
| — | `agnes artifact links ID` | — | readers: prints every link, including the Markdown export |

Create-only fields: `visibility` (all surfaces); REST and CLI also take
`instance_audience` (`--audience`), `comments_open`, `comments_visible`,
`password` (`--password` prompts). With MCP, set those afterwards with
`artifact_settings` / `artifact_password`.

Fields on both create and update: `html` or `markdown` (exactly one),
`markdown_source` (with `html` only), `title`, `summary`, `keywords`,
`design_system` (`<id or slug>@<version>`), `queries` (MCP and REST: the
array of queries; CLI: a `queries.json` file). Update only: `base_version`
(required), `note`, `require_head` (default true: a base that is no longer
the latest version is refused with `409 base_not_head`; false, CLI
`--no-require-head`, is an Editor-only override for deliberately publishing
from an older version). Keep the default and re-read/reapply on conflicts.
Content-grant agents must never use the override.

## Published space curation and effective index

These additions require `artifact_space_reader` under
`artifact_knowledge_spaces`, Postgres and Artifacts enabled. Existing
space operations below retain their existing gate. Curation is server
app-state; it does not change authored versions or independent sharing.

| MCP tool and required arguments | CLI (`agnes artifact …`) | REST relative to `/api/artifacts/{id}` | Who |
|---|---|---|---|
| `artifact_space_curation(artifact_id=ID)` | `space curation ID --json` | `GET /space-curation` | readers |
| `artifact_space_curate(artifact_id=ID, base_revision=N, base_incarnation=TOKEN, home_mode=MODE, index_layout=LAYOUT, members=MEMBERS, navigation_enabled=BOOL, map_initially_open=BOOL)` | `space curate ID --file curation.json [--json]` | `PUT /space-curation` | Editors/manage; new members independently readable |
| `artifact_space_index(artifact_id=ID, representation="json", limit=50, offset=0, q="")` | `space index ID [QUERY] [--markdown] [--limit N] [--offset N] [--json]` | `GET /space-index?representation=json&limit=50&offset=0` | readers, with each member filtered independently |
| `artifact_space_map(artifact_id=ID, focus_path="", current_path="", current_page_id=PAGE, current_version=N, limit=50, offset=0, include_links=False)` | `space map ID [--focus-path PATH] [--current-path PATH] [--current-page-id PAGE] [--current-version N] [--limit N] [--offset N] [--include-links] [--json]` | `GET /space-map` | readers; additional map rollout; locked direct-member titles are visible without content access |

Curation GET returns `{home_mode, index_layout, navigation_enabled, map_enabled, map_initially_open, revision, incarnation,
members: [{id, group_label}], partial}`. PUT JSON is
`{base_revision, base_incarnation, home_mode, index_layout, members}`.
Copy both returned tokens unchanged. `home_mode` is `authored` or `index`;
`index_layout` is `cards`, `compact` or `list`. Optional `navigation_enabled`
changes the root space header; omission preserves its stored value.
`map_enabled` reports availability and is not a write input. Optional
`map_initially_open` changes only the initial map state; omission preserves
the value, and an explicit write requires the map rollout. It never disables
the reader's map control. Map paths are comma-separated share IDs including
the root; use returned URLs and bounded continuations. Cross-links start off.
The complete member-array order defines
global order; `group_label` is null or at most 200 characters. Maximum 1000
members. Never submit replacement from `partial=true`; stale tokens or
unavailable existing members return `409 space_curation_conflict`.
Re-read and reapply, without dropping unseen members.

Index `representation` is `json` or `markdown`, `limit` is 1–100 (default 50),
and visible `offset` is 0–100000 (default 0). Start at zero; follow returned
`next_offset` only as needed. The response is
`{artifact_id, title, home_mode, index_layout, revision,
groups: [{label, items: [{id, title, url, summary, cover_url, group_label}]}],
partial, next_offset, markdown}`; `markdown` is populated for the Markdown
representation. Filtering precedes grouping and no hidden identities/counts/
positions are exposed. More than 1000 source memberships returns
`409 space_index_too_large` rather than silent truncation. These reads
are separate from immutable ordinary `artifact_read`/source/version/export
semantics. Reader-host effective Markdown applies its own reader authority;
see `reader-host.md`. Existing MCP write approval still applies.

## Pages, spaces and agent content editing grants

All require `artifact_knowledge_spaces` and Postgres; use only available
tools. HTML Page publication and Page reader URLs additionally require the
space-reader rollout. These are server app-state, never local pulled files. See
`knowledge-spaces.md` for authority boundaries and conflict handling.
`ID` is an artifact reference; `PAGE` is its stable page ID. All page tools
take `artifact_id`; those targeting a page also require `page_id`.

| MCP tool and additional arguments | CLI (`agnes artifact …`) | REST relative to `/api/artifacts/{id}` |
|---|---|---|
| `artifact_page_list(include_trashed=False)` | `page list ID [--include-trashed] [--json]` | `GET /pages?include_trashed=false` |
| `artifact_page_get(page_id=PAGE)` | `page show ID PAGE [--json]` | `GET /pages/{page_id}` |
| `artifact_page_read(page_id=PAGE, version=N, offset=0, limit=40000, representation="source_markdown")` | `page read ID PAGE [--version N] [--representation source_html] [--offset N] [--limit N] [--json]` | `GET /pages/{page_id}/content?version=N&representation=source_markdown&offset=0&limit=40000` |
| `artifact_page_create(title=TITLE, markdown=TEXT, summary=S?, keywords=K?)` or `artifact_page_create(title=TITLE, html=HTML, markdown_source=TEXT)` | `page create ID --title TITLE --markdown FILE [--summary S] [--keywords a,b]` or `--html FILE --markdown-source FILE` | `POST /pages`, body `{title, markdown}` or `{title, html, markdown_source}` |
| `artifact_page_reserve_ids(count=N)` then `artifact_page_create(..., page_id=ID)` | `page reserve-ids ID --count N [--json]` then `page create ID --page-id PAGE ...` | `POST /pages/reserved-ids`, body `{count}`; then `page_id` on `POST /pages`. Use it before publishing pages that link to each other: each page is then created once |
| `artifact_page_publish(page_id=PAGE, base_version=N, markdown=TEXT, title=TITLE, note=NOTE, summary=S?, keywords=K?)` or HTML plus `markdown_source` | `page update ID PAGE --markdown FILE --base-version N [--summary S] [--keywords a,b]` or `--html FILE --markdown-source FILE --base-version N` | `POST /pages/{page_id}/versions`, body `{markdown, base_version, title?, note?}` or `{html, markdown_source, base_version, title?, note?}` |
| `artifact_page_versions(page_id=PAGE)` | `page versions ID PAGE [--json]` | `GET /pages/{page_id}/versions` |
| `artifact_page_links(page_id=PAGE)` | `page links ID PAGE [--json]` | `GET /pages/{page_id}/links` |
| `artifact_asset_list(after=SHA?, limit=100)` | `asset list ID [--after SHA] [--limit N] [--json]` | `GET /assets?after=SHA&limit=100` |
| `artifact_asset_get(sha256=SHA)` | `asset show ID SHA [--json]` | `GET /assets/{sha256}` |
| `artifact_asset_delete(sha256=SHA)` | `asset delete ID SHA [--json]` | `DELETE /assets/{sha256}` |
| (CLI only: the file is streamed, never a tool argument) | `asset upload ID FILE [--json]` | `PUT /assets`, raw body, `X-Filename` label |
| `artifact_page_outline(page_id=PAGE, version=N?)` | `page outline ID PAGE [--version N] [--json]` | `GET /pages/{page_id}/outline` |
| `artifact_page_section_read(page_id=PAGE, section_id=SEC, version=N?, offset=0, limit=40000)` | `page section ID PAGE SEC [--version N] [--offset N] [--limit N] [--json]` | `GET /pages/{page_id}/sections/{section_id}` |
| `artifact_page_convert_media(page_id=PAGE, base_version=N, idempotency_key=KEY, note=NOTE?)` | `page convert-media ID PAGE --base-version N [--idempotency-key KEY]` | `POST /pages/{page_id}/convert-media`, body `{base_version, idempotency_key, note?}` |
| `artifact_page_section_replace(page_id=PAGE, section_id=SEC, expected_sha256=H, markdown=TEXT, base_version=N, idempotency_key=KEY, note=NOTE?, title=T?, summary=S?, keywords=K?)` | `page section-update ID PAGE SEC --markdown FILE --expected-sha256 H --base-version N [--idempotency-key KEY]` | `PUT /pages/{page_id}/sections/{section_id}`, body `{expected_sha256, markdown, base_version, idempotency_key, note?, title?, summary?, keywords?}` |
| `artifact_page_trash(page_id=PAGE)` | `page trash ID PAGE` | `DELETE /pages/{page_id}` |
| `artifact_page_restore(page_id=PAGE)` | `page restore ID PAGE` | `POST /pages/{page_id}/restore` |
| `artifact_page_move(page_id=PAGE, parent_page_id=PARENT or null, position=N?)` | `page move ID PAGE --parent PARENT\|home [--position N]` | `POST /pages/{page_id}/move`, body `{parent_page_id, position?}` |
| `artifact_space_set(enabled=True)` | `space enable ID` / `space disable ID` | `PUT /space`, body `{enabled}` |
| `artifact_space_members()` | `space members ID [--json]` | `GET /space-members` |
| `artifact_space_member_add(member_id=MEMBER, position=N, group_label=G)` | `space add ID MEMBER [--position N] [--group-label G]` | `PUT /space-members/{member_id}`, body `{position, group_label}` |
| `artifact_space_member_remove(member_id=MEMBER)` | `space remove ID MEMBER` | `DELETE /space-members/{member_id}` |
| `artifact_spaces()` | `space parents ID [--json]` | `GET /spaces` |
| `artifact_agent_content_grants()` | `agent-access list ID [--json]` | `GET /agent-content-grants` |
| `artifact_agent_content_grant(agent_id=AGENT_ID)` | `agent-access grant ID AGENT_ID` | `PUT /agent-content-grants/{agent_id}` |
| `artifact_agent_content_revoke(agent_id=AGENT_ID)` | `agent-access revoke ID AGENT_ID` | `DELETE /agent-content-grants/{agent_id}` |

All space and grant tools also take `artifact_id`. MCP `member_id`
accepts an artifact ID, share ID or reader link; REST uses resolved IDs.
`position` is optional (nonnegative); omit it to append a new member or keep
an existing member's position. Page read `version` is optional; `limit`
accepts 1–200000 characters, with `next_offset` to continue. Page publish
requires `base_version`; `title` and `note` default to null. There is no
page conflict override. The `version`, `title`, `note` and `position` values shown are examples of
optional arguments. Other arguments without shown defaults are required.

Readers can read Pages and readable space memberships. Editors and
agents with an explicit content grant plus independent current read can
perform permitted page content operations, including recoverable trash.
Space changes require Editor rights on the space; adding requires
read access to the member too. Listing/granting/revoking content grants
requires the human Artifact owner: agents and agent PATs are refused.
No grant or membership bypasses existing MCP write approval policy.

### Whole-artifact ZIP

Both need `artifact_knowledge_spaces`, and neither has an MCP tool: the file
is streamed.

| CLI | REST | What it does |
|---|---|---|
| `agnes artifact export ID [-o FILE] [--force] [--scope history\|current] [--json]` | `GET /api/artifacts/{id}/archive?scope=history` | Editor or admin. One ZIP that also opens as an Obsidian vault: a home file, one file per Page, `Comments.md` and `Decisions.md` when they have content, the uploaded assets the selected revisions use (an upload no revision uses is left out) and the history under `.agnes/`. `history` (default) keeps every retained revision and the trashed Pages; `current` takes only what each Page displays now. |
| `agnes artifact import FILE [--as-copy] [--no-wait] [--json]` | `POST /api/artifacts/imports`, body is the ZIP | A person's credential only, not an agent's. Creates a new artifact you own, with its history. Importing the same file twice returns the first import unless `--as-copy`. Read the printed report of what was not carried over. |
| `agnes artifact import-status ID [--json]` | `GET /api/artifacts/imports/{id}` | A person's credential only. State, progress and report of your import. |

Sharing, public and password links, webhooks and live-data settings are not
exported; related-artifact and Space references are, with their ids, titles
and source URLs, so check them before passing a ZIP on. People appear by
display name only, and imported queries stay not runnable
until set up again. The readable files are copies: editing, deleting, renaming
or adding a file next to `Home.md` makes the import refuse the ZIP and name
the files. Never edit an export to change content; publish instead.

## Access and settings

| MCP tool | CLI | REST | Who |
|---|---|---|---|
| `artifact_settings` | `agnes artifact settings ID ...` | `PATCH /api/artifacts/{id}` | Editors |
| `artifact_settings(visibility=)` | `agnes artifact visibility ID instance\|public` | `PUT /api/artifacts/{id}/visibility` | owner |
| `artifact_share` | `agnes artifact share ID --group GROUP_ID\|--user EMAIL --level L` | `PUT /api/sharing/artifact/{id}` | owner, admin |
| `artifact_unshare` | `agnes artifact share ID --remove GROUP_ID\|--remove-user EMAIL` | `PUT /api/sharing/artifact/{id}` | owner, admin |
| `artifact_share_check` | `agnes artifact share ID --user EMAIL --check` | `POST /api/sharing/artifact/{id}/outcome` | owner, admin |
| `artifact_share_get` | `agnes artifact share ID` | `GET /api/sharing/artifact/{id}` | owner, admin |
| `artifact_password` | `agnes artifact password ID [--clear]` | `PUT` / `DELETE /api/artifacts/{id}/password` | owner |
| `artifact_rotate_link` | `agnes artifact rotate-link ID` | `POST /api/artifacts/{id}/rotate-link` | owner |
| `artifact_trash` | `agnes artifact trash ID` | `DELETE /api/artifacts/{id}` | owner, Editors |
| `artifact_set_cover` | `agnes artifact cover set ID FILE` | `PUT /api/artifacts/{id}/cover` | Editors |
| `artifact_clear_cover` | `agnes artifact cover clear ID` | `DELETE /api/artifacts/{id}/cover` | Editors |
| `artifact_restore` | `agnes artifact restore ID` | `POST /api/artifacts/{id}/restore` | owner, admin |
| `artifact_purge(confirm=True)` | `agnes artifact purge ID --yes` | `DELETE /api/artifacts/{id}/purge` | owner |

A trashed artifact is visible only to its owner and admins: an Editor who
trashes one must ask the owner or an admin to restore it.

`artifact_share` ADDS grants; call it again for the same group or email to
change the role. `level`: `reader`/`read` (default), `commenter`/`contribute`,
`editor`/`manage`.

### Settings (`artifact_settings`; only the fields you pass change)

| Field | CLI flag | Values | Meaning |
|---|---|---|---|
| `title` | `--title` | text | Rename the artifact. |
| `status` | `--status` | `draft` \| `final` | `final` freezes versions and head changes, comments stay open; `draft` reopens. |
| `visibility` | `--visibility` | `instance` \| `public` | Owner only. |
| `instance_audience` | `--audience` | `shared` (default) \| `everyone` | For `instance` visibility: only shared groups and people, or every signed-in user. |
| `comments_open` | `--comments-open` / `--comments-limited` | bool, default on | Off: only Commenters and Editors may comment. |
| `comments_visible` | `--comments-visible` / `--comments-private` | bool, default on | Off: each person sees only their own comments; Editors see all. |
| `form_responses` | `--form-responses` / `--no-form-responses` | bool, default off | On: the document's form can hand a reader's answer to a confirmation window (`Agnes.respond`); saved as a comment with `origin=form`. Independent of `comments_open` and `comments_visible`. |
| `reader_menu` | `--reader-menu` / `--no-reader-menu` | bool | The reader page's corner menu. Default set by the instance. |
| `readership_enabled` | `--readership` / `--no-readership` | bool | Record who opens it (`artifact_reads`); readers see a notice. |
| `live_cursors` | `--live-cursors` / `--no-live-cursors` | bool | Signed-in readers see each other's cursor and name (default on); `409 live_cursors_disabled` while the instance switch `artifact_live_cursors` is off. |
| `presentation` | `--presentation` | `off` \| `available` (default) \| `start` | `start` opens the link in presentation mode; `off` hides the Present menu item. |
| `expires_at` | `--expires` | `YYYY-MM-DD`, ISO datetime, or `none` | "Valid until" date. Only on a final artifact (or with `status="final"` in the same call). |
| `expiry_reminder_days` | `--remind-days` | 0-365, `off`, `default` | Reminder lead time; refused (409) while an admin enforces one for all. |
| `expiry_remind_editors` | `--remind-editors` / `--no-remind-editors` | bool | Remind Editors too, not only the owner. |
| `expiry_reminder_agent_id` | `--remind-agent` | agent slug or id, or `none` | An agent that receives the reminder digest; owner or admin only (it runs as the owner). |

`status`, `expires_at` and the three `expiry_*` fields exist only when the
instance uses Draft/Final. Otherwise they read `null` and setting any of
them, even to `null`, answers `409 artifact_status_disabled`.
| `chat_enabled` | `--chat` / `--no-chat` | bool, default off | "Ask Agnes" on this artifact: the reader menu's Ask Agnes item and the companion page. Needs the instance switch `artifacts.chat.enabled` (`409 artifact_chat_disabled` otherwise). |
| `chat_agent` | `--chat-agent` | agent slug or id, or `none` | An agent YOU own whose instructions the companion adopts (`chat_agent_id` in the row); it lends only its instructions, the reader's own access applies. `403 chat_agent_not_owned` for someone else's, `422 invalid_chat_agent` for none of yours. |
| `chat_suggested_questions` | `--chat-question` (repeatable) / `--no-chat-questions` | list of up to 5 strings, `[]` clears | Questions readers are offered as chips on the Ask Agnes page and in a Discuss conversation until the conversation starts; a click puts the question in the composer for the reader to send. One line each, at most 200 characters, duplicates dropped (`422 invalid_chat_questions`). Write 2-4 short, concrete questions a reader would actually ask about THIS document ("Which region drove the Q3 drop?"), not generic ones. |

## Comments

| MCP tool | CLI | REST |
|---|---|---|
| `artifact_comments` | `agnes artifact comments ID [--status S] [--kind K] [--version N] [--origin comment\|form]` | `GET /api/artifacts/{id}/comments` (`?origin=comment\|form`) |
| `artifact_comment_get` | `agnes artifact comments ID --thread T` | `GET /api/artifacts/{id}/comments/{tid}` |
| `artifact_comment` | `agnes artifact comment ID --file notes.md [--title T]` or `--body TEXT --quote Q --version N` | `POST /api/artifacts/{id}/comments` |
| `artifact_comment_reply` | `agnes artifact comment ID --thread T --body TEXT` | `POST /api/artifacts/{id}/comments/{tid}/replies` |
| `artifact_comment_status` | `agnes artifact comment-status ID T --addressed-in N \| --dismiss [--note] \| --reopen` | `PATCH /api/artifacts/{id}/comments/{tid}` |
| `artifact_comment_delete` | `agnes artifact comment ID --thread T --delete` | `DELETE /api/artifacts/{id}/comments/{tid}` |

`artifact_comment` and `artifact_comment_reply` also take `mentions`: a
list of emails (REST: emails or user ids; CLI: `--mention EMAIL`,
repeatable). Only a person who can read that thread can be mentioned
(`422 mention_not_allowed` names the person and nothing is written); they
get an email and a live hint with the link. Threads and replies carry a
`url`: `…/review#rv-thread-<id>` and `…/review#rv-reply-<id>` (the reply
link scrolls to and highlights it). A link grants no access.

## Decisions

| MCP tool | CLI | REST | Who |
|---|---|---|---|
| `artifact_decisions` | `agnes artifact decision list ID` | `GET /api/artifacts/{id}/decisions` | readers |
| `artifact_decision_add` | `agnes artifact decision add ID TITLE [--statement ...]` | `POST /api/artifacts/{id}/decisions` | Editors, or permitted agent content grant plus current read |
| `artifact_decision_update` | `agnes artifact decision update ID DECISION_ID ...` | `PATCH /api/artifacts/{id}/decisions/{did}` | Editors, or permitted agent content grant plus current read |
| `artifact_decision_delete` | `agnes artifact decision delete ID DECISION_ID` | `DELETE /api/artifacts/{id}/decisions/{did}` | Editors, or permitted agent content grant plus current read |
| `artifact_decision_suggest` | `agnes artifact decision suggest ID [--version N]` | `POST /api/artifacts/{id}/versions/{n}/decision-suggestions` | Editors, or permitted agent content grant plus current read |

A decision: `title`, `statement`, `rationale`, `outcome` (`accepted`
default, `rejected`, `deferred`), `decided_by_name` / `decided_by_user_id`,
`decided_at`, `version_number`, `source_thread_ids`, `supersedes_id`.
`suggest` (MCP `number=N`) returns drafts and saves nothing; save one with `add` only after
the user approved it. Decisions can be written on a `final` artifact, not
in the bin. Errors: `409 llm_not_configured`, `409 nothing_to_suggest`,
`502 llm_failed`, `429 rate_limited`, `429 quota_exceeded`.

## Links between artifacts

| MCP tool | CLI | REST | Who |
|---|---|---|---|
| `artifact_links` | `agnes artifact connections ID` | `GET /api/artifacts/{id}/links` | readers |
| `artifact_nearby` | `agnes artifact nearby ID` | `GET /api/artifacts/{id}/nearby` | readers |
| `artifact_review` | `agnes artifact review` | `GET /api/artifacts/review` | readers (rows they may read); only where the `better_search` switch is on |
| `artifact_review_trash` | `agnes artifact review-trash IDS...` | `POST /api/artifacts/review/trash` | Editors, per artifact; only where the `better_search` switch is on |
| `artifact_knowledge` | `agnes artifact knowledge ID [--max-chars N]` | `GET /api/artifacts/{id}/knowledge` | readers; only where the `artifact_knowledge_spaces` switch is on |
| `artifact_link_add` | `agnes artifact link add ID TARGET` | `POST /api/artifacts/{id}/related` | Editors of ID; TARGET must be readable |
| `artifact_link_remove` | `agnes artifact link remove ID TARGET` | `DELETE /api/artifacts/{id}/related/{target_id}` | Editors |

`artifact_list` with `q` also searches the text of the current version;
each row may carry `search_snippet` and the default sort is `relevance`.
Where the `better_search` switch is on, the answer also carries
`search_mode` (`semantic` or `degraded`), `reranked` and `partial`, and a
search ranked by meaning gives each row `best_section` (`heading`,
`snippet`, `page_id`, `page_title`, and where Pages are on the section
address `section_id`, `revision`, `section_sha256` or the reason
`address_unavailable`: `no_markdown`, `too_many_sections`, `not_a_section`,
`no_source_access`, `stale`, `unavailable`). Open an address with
`artifact_page_section_read` (`page_id` `"home"` for the home document,
`version` = `revision`); `artifact_page_section_replace` takes
`section_sha256` as `expected_sha256` and `revision` as `base_version` and
works on Markdown sources only.
A link to another artifact inside a document is recorded as a reference
automatically.

A passage comment is `{"body", "selector": {"exact", "prefix", "suffix"},
"version"}` over REST; `quote`/`prefix`/`suffix`/`version` in MCP. Limits:
document comment 200 KB, passage comment and reply 10,000 characters,
title 200 characters, note 500 characters.

## Live data

| MCP tool | CLI | REST | Who |
|---|---|---|---|
| `artifact_data` | `agnes artifact data ID` | `GET /api/artifacts/{id}/data` | readers (SQL shown to Editors) |
| `artifact_data_status` | `agnes artifact data-status ID` | `GET /api/artifacts/{id}/live-data-status` | readers |
| `artifact_refresh` | `agnes artifact data ID --refresh` | `POST /api/artifacts/{id}/data/refresh` | Editors, `shared` mode |
| `artifact_data_settings` | `agnes artifact data-settings ID [--mode] [--identity] [--cadence] [--remote] [--public-snapshot] [--lock NAME] [--unlock NAME]` | `GET` / `PUT /api/artifacts/{id}/data-settings` | Editors |
| `artifact_code_review` | `agnes artifact code-review ID [--version N] [--rerun]` | `GET /api/artifacts/{id}/code-review`, `POST .../code-review/rerun` | Editors, admins |

How to use them: the `artifact-live-data` skill.

## Readership, webhooks, watches

| MCP tool | CLI | REST |
|---|---|---|
| `artifact_reads` | `agnes artifact reads ID` | `GET /api/artifacts/{id}/reads` |
| `artifact_visits` | `agnes artifact visits ID [--include-uninteracted]` | `GET /api/artifacts/{id}/visits` |
| `artifact_guests` (list only; inviting, role, extend and remove are person-only) | `agnes artifact guests list\|invite\|role\|extend\|remove ID` | `GET`/`POST /api/artifacts/{id}/guests`, `PATCH`/`DELETE /api/artifacts/{id}/guests/{guest_id}` |
| `artifact_utm_link` | `agnes artifact utm-link ID [--source] [--medium] [--campaign] [--term] [--content]` | computed, no server state |
| `artifact_webhook_add` | `agnes artifact webhook add ID --url URL [--events version,comment] [--header "Name: value" \| --header-stdin]` | `POST /api/artifacts/{id}/webhooks` |
| `artifact_webhook_list` | `agnes artifact webhook list ID` | `GET /api/artifacts/{id}/webhooks` |
| `artifact_webhook_test` | `agnes artifact webhook test ID WEBHOOK_ID` | `POST /api/artifacts/{id}/webhooks/{wid}/test` |
| `artifact_webhook_test_url` | `agnes artifact webhook test-url ID URL [--header "Name: value" \| --header-stdin]` | `POST /api/artifacts/{id}/webhooks/test-url` |
| `artifact_webhook_remove` | `agnes artifact webhook remove ID WEBHOOK_ID` | `DELETE /api/artifacts/{id}/webhooks/{wid}` |
| `artifact_watch_channel_add` | `agnes artifact channel add NAME --agent SLUG --instruction TEXT \| --url URL [--header "Name: value" \| --header-stdin]` | `POST /api/me/artifact-watch-channels` |
| `artifact_watch_channel_list` | `agnes artifact channel list` | `GET /api/me/artifact-watch-channels` |
| `artifact_watch_channel_update` | `agnes artifact channel update ... [--header "Name: value" \| --header-stdin \| --clear-header]` | `PATCH /api/me/artifact-watch-channels/{cid}` |
| `artifact_watch_channel_test` | `agnes artifact channel test ...` | `POST /api/me/artifact-watch-channels/{cid}/test` |
| `artifact_watch_channel_remove` | `agnes artifact channel remove ...` | `DELETE /api/me/artifact-watch-channels/{cid}` |
| `artifact_watch_add` | `agnes artifact watch add ID --channel NAME [--events version,comment]` | `POST /api/artifacts/{id}/watches` |
| `artifact_watch_list` | `agnes artifact watch list [ID]` | `GET /api/me/artifact-watches`, `GET /api/artifacts/{id}/watches` |
| `artifact_watch_update` | `agnes artifact watch update ID WATCH_ID --events comment` | `PATCH /api/artifacts/{id}/watches/{wid}` |
| `artifact_watch_remove` | `agnes artifact watch remove ID WATCH_ID` | `DELETE /api/artifacts/{id}/watches/{wid}` |
| `artifact_follow_list` | `agnes artifact follow list` | `GET /api/me/artifact-follows` |
| `artifact_follow_add` | `agnes artifact follow add ID` | `POST /api/me/artifact-follows` |
| `artifact_follow_remove` | `agnes artifact follow remove ID` | `DELETE /api/me/artifact-follows/{id}` |
| `artifact_events` | `agnes artifact events [--after N] [--limit N]` | `GET /api/me/artifact-events` |
| `artifact_recent` | `agnes artifact recent [--limit N] [--cursor C]` | `GET /api/me/recent-artifacts` |
| `artifact_recent_remove` | `agnes artifact recent remove ID` | `POST /api/me/recent-artifacts/remove` |
| `artifact_recent_clear` | `agnes artifact recent clear` | `DELETE /api/me/recent-artifacts` |
| `artifact_recent_settings` | `agnes artifact recent retention [--days N \| --reset]` | `GET`/`PUT /api/me/recent-artifacts/settings` |
| `personal_agent_settings` | `agnes artifact follow settings` | `GET /api/me/artifact-updates/settings` |
| `personal_agent_settings_update` | `agnes artifact follow settings [--auto-follow on\|off] [--digest-time HH:MM\|default] [--timezone TZ\|default] [--pause\|--resume]` | `PATCH /api/me/artifact-updates/settings` |
| `personal_agent_status` | `agnes artifact updates runs` | `GET /api/me/artifact-updates` |
| `personal_agent_rules` | `agnes artifact updates rules` | `GET /api/me/artifact-updates/rules` |
| `personal_agent_rule_set` | — (proposes only, in the person's own chat turn, after approval; the person applies it with `agnes artifact updates rules confirm ID`) | `POST /api/me/artifact-updates/rules` |
| `personal_agent_rule_remove` | — (proposes only, in the person's own chat turn, after approval; the person applies it with `agnes artifact updates rules confirm ID`) | `DELETE /api/me/artifact-updates/rules/{id}` |

Reads and webhooks are for the owner and Editors; watches and channels
belong to the person who creates them. Details: `notifications.md`.

## Design systems

| MCP tool | CLI | REST |
|---|---|---|
| `design_system_list` | `agnes design-system list` | `GET /api/design-systems` |
| `design_system_get` | `agnes design-system show REF` | `GET /api/design-systems/{ref}` |
| `design_system_create` | `agnes design-system create --slug S --name N` / `register FILE` | `POST /api/design-systems` |
| `design_system_version_add` | `agnes design-system version REF FILE` | `POST /api/design-systems/{ref}/versions` |
| `design_system_fork` | `agnes design-system fork REF --slug S --name N` | `POST /api/design-systems/{ref}/fork` |
| `design_system_delete` | `agnes design-system delete REF [--version N]` | `DELETE /api/design-systems/{ref}[/versions/{n}]` |
| — | `agnes design-system update REF --name N --description D` | `PUT /api/design-systems/{ref}` |
| `design_system_import_examples` | `agnes design-system import-examples` | `POST /api/admin/design-systems/import-examples` (admin) |

The bundle, starter and CSS are reader-host routes: `design-systems.md`.

## Admin only

| MCP tool | CLI | REST |
|---|---|---|
| `admin_artifacts_usage` | `agnes admin artifacts usage` | `GET /api/admin/artifacts/usage` |
| `admin_artifacts_overview` | `agnes admin artifacts overview [--section S] [--window N]` | `GET /api/admin/artifacts/overview` |
| `admin_artifacts_inventory` | `agnes admin artifacts inventory [TERM] [--sharing S] [--status S] [--max-opens N] [--inactive-days N] [--sort F] [--all \| --csv]` | `GET /api/admin/artifacts/inventory` |
| `admin_artifacts_public_link_off` | `agnes admin artifacts public-link-off ARTIFACT_ID --reason TEXT` | `POST /api/admin/artifacts/{id}/public-link/off` |
| `admin_artifacts_previews_retry` | `agnes admin artifacts previews-retry --reason TEXT` | `POST /api/admin/artifacts/previews/retry-failed` |
| `admin_artifacts_transfer` | `agnes admin artifacts transfer ARTIFACT_ID --to USER_ID` | `POST /api/admin/artifacts/{id}/transfer-ownership` |
| `admin_artifacts_deactivated_owners` | `agnes admin artifacts deactivated-owners` | `GET /api/admin/artifacts/deactivated-owners` |
| `admin_artifacts_owned_by` | `agnes admin artifacts owned-by USER` | `GET /api/admin/artifacts/owned-by/{user_id}` |
| `admin_artifacts_data_approvals` | `agnes admin artifacts data-approvals [--artifact ID] [--user USER] [--state valid\|not_valid]` | `GET /api/admin/artifact-data-approvals` |
| `admin_artifacts_reassign` | `agnes admin artifacts reassign --from USER --to USER [--artifact ID ...]` | `POST /api/admin/artifacts/reassign` |
| `admin_artifacts_audience` | `agnes admin artifacts audience SERVICE_ACCOUNT_ID [--groups a,b \| --clear]` | `GET` / `PUT /api/admin/service-accounts/{id}/artifact-audience` |
| `admin_artifacts_code_review` | `agnes admin artifacts code-review ARTIFACT_ID --approve\|--revoke --reason TEXT` | `POST /api/admin/artifacts/{id}/code-review` |
| `admin_artifacts_gc` | `agnes admin artifacts gc` | `POST /api/admin/artifacts/gc` |

The only piece without a tool is the visual side-by-side compare (a page for
a person: `/p/{share_id}/diff/{a}..{b}?format=visual` on the reader host);
the text diff is `artifact_diff`.
