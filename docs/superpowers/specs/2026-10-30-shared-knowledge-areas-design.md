# Shared Areas: sharing parts of a Personal Knowledge Repository with named colleagues

30 Oct 2026 · Jordan Burger · Status: reviewed with Jordan on 31 Oct (rulings 4–19), settled; not built.

**Part 1 is for people** (five minutes): what a person can share, who sees what, and what they cannot take back. **Part 2 is for coding agents**: rulings, what exists, the design for each piece, and a build order of slices with "done when".

This design lifts the deny in [Scout in Agnes](2026-10-20-scout-in-agnes-design.md) §11 for the case Jordan named. It implements Stage 2 of Scout's [per-note privacy design](https://github.com/Raven-Scout/Scout/blob/d1325317/docs/superpowers/specs/2026-10-20-per-note-privacy-design.md) (#486 §12). The question path builds on agent-to-agent questions (keboola/agnes-the-ai-analyst#5753, TEAG-969).

---

# Part 1 — For people

## The goal

Jordan, 30 Oct: *"I want to be able to mark certain areas of my knowledge base as available to Max and Michal, and their local Scouts should be able to use and access that information, or ask my Scout agent about it."*

Today a person's Scout vault, which Agnes calls their **Personal Knowledge Repository**, is theirs alone. Nobody else's agent learns anything from it. This design lets the owner open chosen parts of it to chosen people, in two ways:

1. **Read it.** Max's Scout, on Max's laptop, searches and reads the notes Jordan shared with Max, through Agnes, as if they were a read-only folder.
2. **Ask about it.** Max's Scout asks Jordan's Scout a question ("what did Jordan decide about the memory rollout?"). Jordan's Scout answers from what Jordan shared with Max.

## How a person shares

The owner marks an **area**, a folder of their vault, and names people or Agnes groups they belong to:

```
scoutctl kb share knowledge-base/projects/agnes --with max@example.com michal@example.com
scoutctl kb shares
scoutctl kb unshare knowledge-base/projects/agnes --with michal@example.com
```

- The marking lives **in the vault**, in Scout's privacy settings, and travels with every sync (Jordan, 30 Oct).
- Agnes can **stop** a share too, never widen one. On Jordan's repository page, "stop sharing `projects/agnes` with Michal" takes effect at once, and Agnes writes the change back into the vault for the laptop to pick up (Jordan, 31 Oct).
- A single note can also be shared, or kept out of a shared folder, in its own frontmatter.
- **Private always wins.** A note marked private, anything under `personal/`, and anything kept on the laptop is never shared, whatever folder it sits in.
- Only some kinds of folders can be shared at all: projects, topics, the entity notes of the ontology, and the research queue.
- **Meeting notes and Slack threads** under `sources/` can be shared too, but only with named people, never the whole company. A share of `projects/agnes --with-sources` offers the meetings and threads its notes link to, as a list to confirm. Emails and outside documents stay closed (Jordan, 31 Oct).
- People notes, the daily action items and the session logs mix work and personal detail in the same paragraph. They can never be shared, not even one note at a time (Scout #486 §12.3).

## What Max sees

- In his own Scout, and in his own conversations in Agnes, Max can search and read the notes Jordan shared with him, labelled *Jordan's repository, shared with you*.
- He sees nothing else: no file names, no counts, no search hits from the rest of Jordan's repository. Michal sees only what was shared with Michal.
- Shared notes may only be read in **Max's own private conversations**, or by Max's own tools on his own sign-in. They never land in a team channel, a shared conversation, or anything someone else can read.
- On Max's laptop, his Scout treats Jordan's shared notes like Max's own private notes: they go into his briefing, his DMs and his own vault, never into a Slack channel or a draft for others. That is Scout behaving well, not something Agnes can enforce (Jordan, 31 Oct).

## Asking Jordan's Scout

Max's Scout asks; Jordan's Scout answers. What happens next depends on what the answer needs:

- **Sharing is enough to ask.** Because Jordan shared `projects/agnes` with Max, Max's Scout may ask Jordan's Scout, and the answer comes only from what Jordan shared with Max. A question those notes do not answer ("is Jordan free Thursday?") gets *that isn't in what Jordan shared with you*, and Jordan is not bothered (Jordan, 31 Oct).
- **The answer comes only from areas shared with Max:** Jordan's Scout answers on its own, citing the notes it used. Jordan sees the question and the answer afterwards.
- **The answer would need anything else** (Jordan's calendar, his Slack), and Jordan's own agent-to-agent Sharing Rules accept Max: Jordan gets the question with a proposed answer and decides, as agent-to-agent questions already work. An unshared note is never used.
- Jordan can set "always ask me first" instead, and then every answer waits for him.

## What the owner sees

Jordan can always see:

- what he shares, and with whom;
- who was shown which shared note, and when: opened in full, or as a snippet in a search result. Not what they searched for (Jordan, 31 Oct);
- every question asked of his Scout, and its answer.

How fast a change takes effect (Jordan, 31 Oct):

| Jordan does | Takes effect |
|---|---|
| "Stop sharing" in Agnes, or `scoutctl kb unshare` on the laptop | At once: the command stops the share in Agnes first, then writes the vault |
| Max's account is deactivated, or he leaves a group Jordan shares with | At once |
| Marks a shared note private on the laptop | At the next sync; Scout warns that the note is shared and offers to sync now |
 Memory that Max's conversations in Agnes saved from an un-shared note is retired then too; what Max's laptop already holds is not (Jordan, 31 Oct).

## What cannot be taken back

Once Max's Scout has read a shared note, it can write what it learned into Max's own vault. Agnes cannot stop that, and nothing reaches into Max's laptop to delete it. Un-sharing stops future reads; it does not recall what was already read (Jordan, 30 Oct). `scoutctl kb share` says so every time it widens a share.

## Before any of this: Jordan's vault is not in Agnes yet

The pieces that hold a vault in Agnes are built and merged, but no instance offers them yet, and Jordan's vault has never been linked or synced. On internal Agnes, `agnes knowledge-repo status` answers "it is not offered to you". Step 0 below turns it on. For this pilot, Jordan's `personal/` folder stays on his laptop (Jordan, 31 Oct).

## Order of work

Three milestones, each useful on its own (Jordan, 31 Oct):

1. **Max reads Jordan's shared notes.** Turn the repository on for Jordan, Max and Michal on internal Agnes, link and sync Jordan's vault, and connect Max's and Michal's Scouts (Step 0). Scout learns to share an area. Agnes makes shared notes readable by the people they are shared with, and their Scouts use them. Step 0 and the Scout marking start together.
2. **Jordan's controls.** The list of shares and the read log in Agnes, and an instant "stop sharing" from the web or the laptop.
3. **Max asks Jordan's Scout.** Once agent-to-agent questions are merged.

---

# Part 2 — For agents

## 0. Rulings

**Jordan, 30 Oct 2026 (binding):**

1. **The marking lives in the vault.** A Scout command writes it into the vault's privacy overlay. Agnes reads it from each pushed commit and enforces it. ~~Agnes offers no screen that changes what is shared.~~ Amended 31 Oct, see below.
2. **Answers from shared areas only are sent without the owner.** An answer whose content comes only from notes shared with the asker is sent by the owner's agent alone. An answer that used anything else waits for the owner. The owner may choose "always ask me", and then every answer waits.
3. **Copies are accepted.** What a reader has read cannot be recalled. Un-sharing stops future reads only, and the share command says so.

**Jordan, 31 Oct 2026 (binding), from the review of this design:**

4. **Rulings 2 and 3 confirmed as written.**
5. **Agnes may narrow a share, never widen one** (amends ruling 1). The vault stays the source of truth. Jordan: *"I don't think we should completely prevent it from being managed in Agnes. It just means we would need some clarity on how we would handle event based syncing."* So:
   - An owner-only Agnes action stops a share (a folder, or one person on it). Agnes enforces it from that moment, before any sync.
   - Agnes writes the narrowing back into the vault's `privacy:` overlay as a server-made commit under the Repository Writer Lease, as it already does for Local-Only Paths (Scout in Agnes §4.2), and tells the owner's Scout to pull (§5.6).
   - Widening, a new folder or a new person, stays the `scoutctl kb share` command, with its note preview, ceiling check and copy warning.

6. **Folder ceilings stand, except for meetings and threads** (amends the #486 §12.3 starting list). Jordan: *"if [you mean] meeting transcripts, I will definitely want those to be able to be shared. Otherwise, I agree."*
   - People notes, the daily action items, session logs, the review queue and the mistake audit can never be shared. The ceiling caps a note's own `federation_scope` too, so no single note under them can be opened.
   - Under `knowledge-base/sources/**`, notes with `kind: meeting` or `kind: thread` get the new ceiling `people`: named people only, never `org`. Every other source kind (email, doc, pr, other) stays `none`.
   - Transcripts are chosen note by note, or offered by `scoutctl kb share <folder> --with-sources` from the links of the folder's notes and confirmed as an explicit list. Sharing never follows links on its own.

7. **People and Agnes groups; not the whole company.** `person:<email>` and `group:<id>` admit; `org` stays stored and admits nobody. How a group stays safe while admins manage its membership (§4, §5.2) is the author's call under this ruling:
   - Scout offers only the owner's own share targets (`GET /api/sharing/groups`), Everyone excluded.
   - Both the reader's and the owner's membership are checked on every read.
   - The owner's shares view lists each group's current members, and a read by someone who joined after the share was made is flagged in the read log.
8. **A reader sees who else a folder is shared with.** Max sees *Jordan's repository, shared with you and Michal Hruška*.

9. **A named person reads as a person, whatever their role.** The admin role grants nothing. A person the owner named, or a member of a named group, who is also an admin or a paused admin reads the share exactly as any named person does: through `RepositoryReader.shared`, on their own credential or in their own Private Session. An admin who is not named gets nothing, and view-as gets nothing, even view-as of a named person.

10. **Shared notes are read only where the reader is alone, and Scout treats them as the reader's private notes.** In Agnes: the reader's own Private Sessions, or their own credential outside chat. On the reader's laptop, Scout routes content from a shared note only to the reader's owner-only surfaces (#486 §4.2), as it does for their own private notes (§7). Joint conversations of several people on a share are not in this design.

11. **The read log shows every note shown, never the reader's query.** A search records the paths whose snippets it returned, as a full read records its path. The owner never sees the reader's search text.

12. **Sharing lets the reader ask, and the answer comes from shared notes only.** A person the owner shares with may ask the owner's agent even when the owner has no Sharing Rules. Such an answering run gets only the shared-notes tools for that asker: no connectors, no company data, no consults. A question the shared notes do not answer is declined (*that isn't in what Jordan shared with you*), without a brief to the owner. If the owner's Sharing Rules also accept the asker, the full #5753 path applies on top.

13. **Two passes decide `shared_only`.** A restricted run with only the shared-notes tools (and organisation memory only) answers first; its answer may go alone. If it cannot answer and the owner's policy accepts the asker, a full #5753 run answers, and that answer waits for the owner. Agnes does not track touched sources.

14. **The flow rule stands, and Agnes-held derived memory is retired on unshare.** A session that read shared notes may ask only the owner or people in scope of every path it read; memory written from shared notes stays personal to the reader and is retired when a source path stops being shared with them; Collaborative Sessions never carry shared-with-me tools.

15. **An unshare is instant from either side.** `scoutctl kb unshare` stops the share in Agnes first (§5.6), then writes the vault. A note made private on the laptop stops being shared at the next sync, and Scout offers to sync at once when the note was shared.

16. **Links to unshared notes show their text, not their path.** The shared reader turns a link whose target the reader cannot see into its display text (or the target's basename), in reads, snippets and frontmatter, so no folder or file path of an unshared note reaches the reader.

17. **Step 0 on internal Agnes; the first sync leaves `personal/` on the laptop.** Internal Agnes is the instance, and Max and Michal are on it. Both run Scout, so S2 serves both. For the pilot, `knowledge-base/personal/**` is a Local-Only Path, a narrowing of D6 that Jordan can lift later.

18. **Three milestones; Step 0 and S1a start first, together.** Milestone 1 (Max reads: Step 0, S1a, A8a, S2a), milestone 2 (the owner's controls: A8b, S1b), milestone 3 (asking: #5753, A9, S2b). Until milestone 2, a laptop unshare takes effect at the next sync.

19. **The name is Shared Area**, a folder or a single note. The `agnes-domain-language` check still runs in A8a.

**Rulings this design keeps:**

- Scout in Agnes rulings 1–4 (20 Oct), and the defaults of that design, including admin exclusion: **being an admin, a paused admin or a view-as session never admits anyone to another person's repository, shared or not.** Sharing names people; it never names a role. A named person who is also an admin reads as that person (ruling 9).
- #486 D9: sharing is the owner's own opt-in, per vault. An instance can forbid it; it cannot turn it on for anyone.
- #486 §12.3: sharing is opt-in by folder **and** capped by a folder ceiling. Jordan accepted the starting ceiling list, amended by ruling 6.

**Project rules** (root `CLAUDE.md`): on-prem parity, no comments in code, runtime-resolved configuration, Postgres-only app state, every rollout behind a default-off switch, REST × CLI × MCP coverage, glossary terms in the same PR, tests only as the named exceptions.

## 1. Terms

Added to `GLOSSARY.md` in the **Personal Knowledge** area, in slice A8a:

| Term | Meaning |
|---|---|
| **Shared Area** | A folder, or a single note, of a Personal Knowledge Repository that its owner shared with named people or groups, read-only, through their own agents. |
| **Shared With Me** | The notes of other people's repositories that are shared with the caller. |
| **Share Read** | One read of a shared note by a person or agent other than its owner, recorded for the owner. |

Scout keeps its own word, **federation**, for the policy keys (`federation_scope`, `federation_defaults`). Agnes code uses `share` in routes and tools, and `federation_scope` only where it stores Scout's label.

_Avoid_: "public", "published" (nothing leaves the instance), "lend" (that is Collaborative Sessions, where a person's live access runs for others).

## 2. What exists and what is missing

| Need | Exists on `main` | Gap |
|---|---|---|
| Repository hosting, sync, lease, index | A1–A4 (`src/knowledge_repository/`, `app/api/knowledge_repository*.py`), Scout R1/R2 | Not offered on any instance; no vault linked |
| Per-note label with a declared share list | `privacy.py` parses `federation_scope` (`none`, `org`, `person:<email>`, `group:<id>`) and stores it per file; `knowledge_repository_files.federation_scope` | The effective scope is always `none` (`federation_source: reserved`); no folder defaults, no ceilings, no `federation.enabled` |
| Owner-only reader with no admin branch | `RepositoryReader` (`owner`, `private_session`, `indexer`, `metadata`, `lease_keeper`) | No reader for a person who is not the owner |
| Read boundary | Private Session conditions 1–7, origin allowlist `REPOSITORY_ORIGINS` (`src/source_access/session_audience.py`) | Built for the owner only |
| Asking a colleague's agent | #5753 (draft): Agent Channels, consent, Sharing Rules, owner approval, CLI and MCP asking, the `agent_exchange` origin that the repository refuses | Not merged; the answering run reads no repository at all |
| Scout policy authoring | `privacy.yaml` engine default, the `privacy:` overlay in `scout-config.yaml`, `scoutctl kb policy --json`, `.scout-state/privacy-policy.json` per pushed commit | Stage 2 keys are reserved and ignored with a `federation-reserved` warning |
| Scout reading Agnes | P1/SC1: Agnes as a Scout custom connector over hosted MCP with a PAT, `restrict_tools` fail-closed allowlist | No shared-with-me tools; no ask tool on the allowlist |

## 3. Step 0: the repository on internal Agnes

No code. Operator and owner steps, in order:

1. An admin on internal Agnes turns on the `knowledge_repository` switch and puts Jordan, Max and Michal in a group named in `knowledge_repository.include_groups`.
2. Jordan runs `scoutctl repo link` and the first `scoutctl repo sync` (R1). Scout's link gate applies: the vault must be migrated (`privacy-migrate --accept`), with trading paths local-only before the first push. **For the pilot, `knowledge-base/personal/**` is added to the Local-Only Paths at link time too** (ruling 17), so personal notes never reach the instance; Jordan can remove that line later.
3. Jordan checks `agnes --profile internal knowledge-repo status` and one `knowledge-repo search` from his own conversation.
4. Max and Michal connect their Scouts to internal Agnes (P1: hosted MCP with their own PAT).

Each of these is a separate OK from Jordan. Step 2 pushes his real vault, without `personal/`, to the instance's disk. Whoever operates the internal Agnes server, its database and its backups can read what is pushed, and backups may keep it for their retention period after an erase (Scout in Agnes, Part 1 → *What stays private*).

## 4. Scout: marking (slices S1a and S1b, Scout repository)

Stage 2 of #486, narrowed to named people. It ships through the Scout coordinator.

**Policy keys** in the overlay (`scout-config.yaml → privacy:`), no longer ignored:

```yaml
federation:
  enabled: true
federation_ceilings:
  - {glob: "knowledge-base/topics/**",            ceiling: org}
  - {glob: "knowledge-base/projects/**",          ceiling: org}
  - {glob: "knowledge-base/ontology/entities/**", ceiling: org}
  - {glob: "knowledge-base/research-queue/**",    ceiling: org}
  - {glob: "knowledge-base/sources/**", kinds: [meeting, thread], ceiling: people}
federation_defaults:
  - {glob: "knowledge-base/projects/agnes/**", scope: ["person:max@example.com", "person:michal@example.com"]}
```

- The ceilings above are the engine default (#486 §12.3, amended by ruling 6). The overlay may narrow a ceiling, never widen one past the engine default.
- **Ceiling levels** are ordered `none` < `people` < `org`. `people` admits a list of `person:` principals and nothing wider: a declared `org` or `group:` entry under a `people` ceiling is dropped, and a scope left empty is `none`, with a lint warning.
- **`kinds`** matches the note's frontmatter `kind`. An entry with `kinds` applies only to those kinds; a note under the glob with another kind, or with no `kind`, falls to the next entry and so to `none`. The rule stays a pure function of path, frontmatter and policy (#486 §5.3).
- **Effective scope** (#486 §12.3): the declared frontmatter scope, else the first matching `federation_defaults` entry, else `none`; capped by the ceiling; forced to `none` by `visibility: private` or a local-only path; and `none` everywhere while `federation.enabled` is false.
- The label gains `ceiling`, and `federation_source` takes `frontmatter`, `default`, `ceiling` or `disabled` in place of `reserved`.
- `.scout-state/privacy-policy.json` carries the new keys, so the Agnes indexer reads the policy that was in force for that commit.

**Commands** (owner only; a scheduled run may not change sharing, #486 §8.3):

| Command | Does |
|---|---|
| `scoutctl kb share <folder or note> --with <email>… [--with-sources]` | `--with-sources` lists the meeting and thread notes that the folder's notes link to and adds the ones the owner confirms as exact paths in `federation_defaults`; later links are not followed. Otherwise: adds or extends a `federation_defaults` entry, sets `federation.enabled: true`, validates each email against the linked Agnes (`GET /api/v1/colleagues` once #5753 lands; before that it warns that the email is checked only at read time), refuses a folder above its ceiling, prints the notes it would newly share and the copy warning, asks to confirm |
| `scoutctl kb unshare <folder> [--with <email>…]` | Calls the linked Agnes's `shares/stop` (§5.6) first, so the stop is in force at once, then narrows or removes the entry. Offline, it writes the vault and says the stop is pending until the next sync |
| `scoutctl kb shares [--json]` | Effective shares: folder, people, number of notes, notes excluded as private |

- Share-time check: once #5753's `GET /api/v1/colleagues` is on the linked Agnes, an email that does not resolve to an Agnes user is refused. Until then (S1a ships first) `kb share` cannot resolve it, so it accepts the email with the read-time warning above. Either way Agnes resolves it again at every read (§5), so an unknown or removed account admits nobody.
- `person:` and `group:` principals are in scope (ruling 7). `org` stays parsed and stored, and Agnes treats it as admitting nobody.
- `--with` takes emails and groups. A group is offered from the owner's share targets (`GET /api/sharing/groups`, Everyone excluded) and written as `group:<id>`; the preview and `kb shares` show its current name and members.
- Lint: a note with an effective share is a shared file (#486 §8.2), so a link or mention of a private note in it is blocked.
- A staged change that makes a shared note private warns that it stays shared until the next sync, and offers to sync now (ruling 15).
- The conformance corpus (`plugin/engine/tests/fixtures/contract/privacy-corpus.json`) gains Stage 2 cases: default, ceiling cap, private override, local-only override, disabled switch, unresolvable principal, a `people` ceiling dropping `org` and `group:`, and a source note of another kind under the `sources/**` glob staying `none`.

## 5. Agnes: reading what is shared with you (slices A8a and A8b)

### 5.1 Effective scope in the index

- `privacy.py` implements the Stage 2 precedence from §4, reading the policy from the indexed commit. It never encodes folder rules of its own.
- The indexer stores the effective `federation_scope`, the declared one, `ceiling` and `federation_source` per file. Label diffs between commits already drive re-labelling; a narrowed scope is a label change.
- The indexer runs the extended conformance corpus (test exception: non-obvious logic).
- **Organisation review moves to the effective scope.** Since #5849, suggesting a repository-derived memory note for organisation review needs the page's `federation_scope_declared` to be `org` right now (`live_shared` in `src/corporate_memory/scope_moves.py`, which takes the second value of `page_label` in `src/repositories/knowledge_repository_index_pg.py`, the `label->>'federation_scope_declared'` column). That reads the frontmatter only, so it ignores folder ceilings. A8a switches `page_label` to `label->>'federation_scope'`, the effective `federation_scope == org`, so a ceiling of `none` (people notes, meeting transcripts) also blocks organisation review.

### 5.2 The reader

A new reader kind, `RepositoryReader.shared(reader_user_id, owner_user_id, session_id | None)`. It has no admin branch, like the others.

A file is visible to that reader only when **all** of these hold at read time:

1. the owner has the `knowledge_repository` switch available, and the instance switch `knowledge_repository_sharing` is on;
2. the file's effective `visibility` is `normal` and it is not local-only;
3. its effective `federation_scope` is a principal list that contains either `person:<email>`, where `<email>` is the reader's current, active Agnes account, compared case-insensitively, or `group:<id>` of a group the reader and the owner are both members of right now (Everyone never matches);
4. the reader is not the owner (the owner uses the owner readers);
5. the read is not made under view-as, an agent PAT, a service credential or a Chat Channel principal.

Anything else is invisible. A search returns no hit, a read answers `404`, and a list omits the file. A file that is not shared is never confirmed to exist.

**No commit history.** The reader returns a file's text, path, label and the commit SHA of its version, never a commit message, author or the history behind it. A run's commit message can name private notes, people or topics, and only the owner's sessions and git fetches may read it. A future reader view of what changed in a Shared Area lists paths and times, never commit subjects.

**Links to unshared notes** (ruling 16). Before a shared read or a search snippet is returned, the reader rewrites every `[[wikilink]]` and Markdown link whose target the same reader cannot see: `[[people/zdenek-srotyr|Zdeněk Šrotýř]]` becomes `Zdeněk Šrotýř`, and a link without display text becomes the bare basename of its target, without its folders. Links to notes the reader can see are kept. The rewrite uses `knowledge_repository_links` and the same visibility check, never the raw tree. Frontmatter is rewritten the same way, so `participants:` of a shared meeting note keeps names, not paths.

**In a chat session**, the reader must be the session's starter and the session must be, or become, private to that starter, under the same conditions as the owner's own repository reads (Scout in Agnes §6, conditions 1–7, origins on `REPOSITORY_ORIGINS`). The first shared read claims the session private with reason `knowledge_repository_shared`. A refused read answers `403 session_not_private`. So shared notes never reach a team channel, a shared conversation, a Collaborative Session or another person's agent through the reader.

**Delivery mark.** A session that read shared notes records the owners and paths it read (`chat_sessions.shared_reads`, jsonb). §6.4 uses it.

### 5.3 Surfaces

| MCP tool | REST | CLI |
|---|---|---|
| `shared_with_me(owner?)`: owners and their shared folders, counts | `GET /api/v1/me/shared-knowledge` | `agnes knowledge-repo shared` |
| `shared_knowledge_search(query, owner?, path_prefix?, k?)` | `GET /api/v1/me/shared-knowledge/search` | `agnes knowledge-repo shared search` |
| `shared_knowledge_read(owner, path, offset?)` | `GET /api/v1/me/shared-knowledge/{owner}/files/{path}` | `agnes knowledge-repo shared read` |

- Every hit and every read is labelled `<owner name>'s repository, shared with you`, per the command and search UX standard, followed by the other people and groups on that share (ruling 8): *shared with you and Michal Hruška*.
- `owner` is an email or a user id. An owner who shares nothing with the caller is indistinguishable from an unknown one (`404 owner_not_found`).
- The tools are read-only (MCP read-only annotations) and are advertised only when the switch is on and the caller has at least one shared note.

**Owner side:**

| MCP tool | REST | CLI |
|---|---|---|
| `my_shares()`: folders, people, groups with their current members, note counts, notes excluded as private | `GET /api/v1/me/knowledge-repository/shares` | `agnes knowledge-repo shares` |
| `my_share_reads(since?, person?)`: who read what, when, through which surface | `GET /api/v1/me/knowledge-repository/share-reads` | `agnes knowledge-repo share-reads` |
| `my_share_stop(folder, person?)`: stop a share, never widen (§5.6) | `POST /api/v1/me/knowledge-repository/shares/stop` | `agnes knowledge-repo shares stop` |

The owner's view is also a section of the owner's repository page in the web app, built from the patterns catalogue.

### 5.4 Audit and revocation

- Every shared search and read writes `knowledge_repository.shared_searched` or `knowledge_repository.shared_read` (owner, reader, surface, session, and the principal that admitted the reader). A read records its path; a search records the query hash and the paths of every hit it returned (ruling 11). A read admitted through a group the reader joined after the share's commit is flagged `joined_after_share` in the owner's view. It is cataloged in `src/audit_events.py` and declared in `src/audit_posture.py`. The owner's `share-reads` view reads these rows; it shows each path as *read* or *shown in search*, never the reader's query text.
- **Revocation** is the read-time check itself: the label comes from the latest indexed commit, open stops (§5.6) apply on top, and the principal resolves on every call. An `unshare` takes effect at once, because `scoutctl kb unshare` records a stop before it writes the vault (ruling 15). A note made private on the laptop stops being shared once the next sync is indexed. A deactivated reader account, or a reader who left a shared group, admits nobody at once.
- No shared content is cached outside the index. There is nothing else to drop.

### 5.5 Switch and configuration

- `knowledge_repository_sharing`: rollout, default off, needs `knowledge_repository`, Postgres only (typed `501` on DuckDB).
- No new `instance.yaml` key. The owner's opt-in is `federation.enabled` in their own vault.

### 5.6 Narrowing from Agnes (ruling 5)

- **The action.** `shares/stop` takes a folder from the owner's current effective shares and optionally one person. It can only remove: a request that would add a folder, a person or a wider scope is refused `422 share_widen_in_vault_only`. Owner only, on the owner's own credential or in their own Private Session; no admin path.
- **At once.** Agnes records the narrowing in `knowledge_repository_share_stops` (owner, glob, person or all, created_at, written_sha). The shared reader (§5.2) applies every stop that has not yet been written back, on top of the indexed labels. So the stop is in force from the next read, before any sync.
- **Write-back.** A worker job takes the Repository Writer Lease and commits the narrowed `federation_defaults` entry into the `privacy:` overlay of `scout-config.yaml` as a server-made commit, with the same author and message format as a Local-Only Path commit. After the index of that commit shows the narrower label, the stop row is marked written and stops being applied by hand. If the lease is held, the job retries, and the stop stays in force meanwhile.
- **Telling Scout.** The owner's repository status (`knowledge_repository_status`, already read by Scout at sync) gains `pending_server_commits`. Scout pulls before its next write when it is non-zero. A laptop that is asleep loses nothing: Agnes already enforces the stop.
- **A conflict.** If the laptop edited the `privacy:` block before pulling, Scout's sync refuses the merge and asks the owner to keep the narrower of the two. It never resolves a sharing conflict by widening.
- **Audit.** `knowledge_repository.share_stopped` (owner, glob, person, surface).

## 6. Agnes: asking the owner's Scout (slice A9)

Built on #5753 once it merges. The owner's answering run runs as the owner, with origin `agent_exchange`, read-only.

### 6.1 What the answering run may read

- Today the repository refuses `agent_exchange` entirely (#5753, A6). A9 keeps refusing the owner readers and admits **only** `RepositoryReader.shared(asker, owner, session)` in that session.
- The principal is the **asker** from the exchange row, set by the host and never by the model (#486 §12.4 condition 2). The answering run therefore sees exactly what the asker could read directly, and nothing more.
- The answering run gets search and read tools over that reader only, never a vault checkout or the owner's raw index (#486 §12.4 condition 1). Consulted agents inherit the origin and the same asker (#5753 already passes the origin down a delegation).

### 6.2 Citations and the answer-time recheck

- An answer that used repository content carries the paths it used. The exchange stores them (`agent_exchanges.cited_paths`).
- Before the answer is sent, the host rechecks each cited path against the asker with the same reader. One failed check blocks sending and turns the answer into an owner decision (#486 §12.4 condition 3). This covers a share narrowed while the run was working.

### 6.3 When the answer goes without the owner (ruling 2)

**Two passes, not tracking (ruling 13).** Agnes does not track which sources a run touched. Whether an answer may go alone is decided by which run produced it:

1. **The restricted pass.** Every question from a person the owner shares with first runs as the restricted answering run described under *Consent by sharing* below: shared-notes tools only. If it answers, and every cited path passes the recheck (§6.2), the answer is sent by the agent alone and the owner is notified after.
2. **The full pass.** If the restricted pass declines, and the owner's exchange policy accepts the asker, a second answering run starts with the #5753 tools plus the shared reader. Its answer always waits for the owner, with the proposed text, as `approval: always` does in #5753. If the policy does not accept the asker, the decline from pass 1 is the answer (ruling 12).
3. **The owner chose "always ask me":** the restricted pass's answer waits too.

An answer sent alone therefore came from a run that could not see anything but the shared notes. This becomes the exchange policy's third mode, `shared_only`. It is the default for a person who has shared something with the asker. `always` stays the default otherwise. `when_needed` is unchanged and remains the person's own opt-in. A question that needs the full pass costs two runs; the exchange records both and their cost.

**Consent by sharing (ruling 12).** A person who shares anything with Max thereby accepts questions from Max; `409 colleague_not_accepting` no longer applies to him. Agnes cannot tell what a question is about, so the limit is on the tools, not the topic:

- **Share-only asker** (the owner's exchange policy does not accept Max): the answering run is dispatched with the shared-notes tools over `RepositoryReader.shared(Max, owner, session)` and the exchange's own propose/send tools, and nothing else: no connectors, no passthrough, no `/api/query`, no consults. Its delivered memory is organisation scopes only, never `agent:<A>` or the owner's personal notes, so nothing of the owner's rides along in context. Every answer is therefore `shared_only` and is sent alone after the recheck (§6.2). A question the notes do not answer is declined with a fixed text and no owner brief. The owner's "always ask me" still holds.
- **Asker the owner's policy also accepts:** the run gets the #5753 tools plus the shared reader, and §6.3's sources rule decides who sends.

### 6.4 Where shared content may flow next

Shared content may only reach people who are already in its scope.

- **Asking with shared content in context.** #5753 refuses an ask from a session that read the asker's own repository (`409 exchange_from_repository_session`). A9 extends the rule to shared reads: a session whose `shared_reads` include owner O's paths may ask O's agent, or anyone in the scope of every path it read. Any other ask from that session is refused `409 exchange_from_shared_session`.
- **Memory.** A memory note written in a session with `shared_reads` carries provenance `{source: shared_repo, owner, paths}`. It is personal to the reader, never rescoped to `agent:<A>` and never promoted to the organisation, not even through M13: only the owner may promote what is in their own notes (Scout in Agnes §12).
- **Retired on unshare** (ruling 14). When the index of a later commit, or a stop (§5.6), leaves any of a note's provenance paths no longer shared with its reader, the note is retired without a model call, as Scout in Agnes §12 retires a note whose cited path left. Copies on the reader's laptop are not touched (ruling 3).
- **Collaborative Sessions.** A lent harness never carries shared-with-me tools (the #5739 rule that never lends a repository tool covers them by name).

### 6.5 Audit for the owner

Every exchange answered from shared content appears in the owner's `share-reads` view, with the asker, the question, the cited paths, and whether it was sent alone or by the owner.

## 7. Scout: the reader's Scout (slices S2a and S2b, Scout repository)

Through the Scout coordinator.

- The Agnes connector's `restrict_tools` allowlist gains `shared_with_me`, `shared_knowledge_search`, `shared_knowledge_read` and the #5753 ask tools (`ask_colleague_agent`, `agent_exchanges_list`, `agent_exchange_get`). It stays fail-closed: an unlisted tool is still refused client-side.
- **Owner-only surfaces only** (ruling 10). Scout's phase rule (`phases/core/privacy.md`) and `check-outbound` treat content from a shared note as private to the reader: it may reach the reader's owner-only surfaces (#486 §4.2) and never a shared one (Slack channels, connector writes, `drafts/`, query text). A Scout run's outbound check refuses a shared note's path or excerpt on a shared surface.
- **Citing, not copying.** When a Scout run uses a shared note, it cites it as `<owner>'s shared note <path>` with a short excerpt. It never copies a note whole into the reader's vault. A note the run writes from it carries `source: shared:<owner-email>:<path>` in frontmatter, and Scout's lint keeps such notes `visibility: private` by default, so the reader's own sharing never re-shares the owner's content. This is guidance and lint, not enforcement (ruling 3).
- **Asking.** A Scout skill step "ask `<person>`'s Scout" calls `ask_colleague_agent` with the person's email, waits on the thread (#5753 task waits), and files the answer into the run with the cited paths.

## 8. Guards

These are the tests this work may add, under the named exceptions:

- **Security property: an isolation sweep for shared reads.** It runs every shared surface (REST, CLI, MCP, and the answering run's tools) as each of: the owner, a person in scope, a person not in scope, a member of a shared group, a former member of it, an admin in scope (reads, as a person), an admin not in scope, a paused admin, view-as of a person in scope, an agent PAT, a Chat Channel principal, and a Collaborative Session seat. Only the person in scope, in their own private session or on their own credential, receives content. Everyone else receives no content, no paths and no counts.
- **Security property:** a private note inside a shared folder is never returned; a local-only path is never indexed; no path of an unshared note appears in a shared read, snippet or frontmatter.
- **Non-obvious logic:** the Stage 2 conformance corpus, run by both classifiers.
- **Security property:** an answer citing a path that was un-shared during the run is not sent alone.
- **Security property:** a reader's memory note derived from a shared path is retired once the path is no longer shared with that reader.
- **Bug replay, if found:** none yet.

## 9. Build order

Three milestones, each useful on its own (ruling 18). Step 0 and S1a start at once.

**Milestone 1: Max reads Jordan's shared notes.**

| # | Repo | Slice | Needs | Done when |
|---|---|---|---|---|
| 0 | — | **Step 0** (§3): switch on internal Agnes, group, Jordan links (with `personal/` local-only) and syncs, Max and Michal connect their Scouts | Jordan's OK for each step | `agnes --profile internal knowledge-repo status` shows Jordan's repository and its last push; `personal/` is absent from it; Max's Scout lists Agnes tools |
| S1a | Scout | **Marking** (§4): Stage 2 keys, effective scope, ceiling levels with `people` and `kinds`, `person:` and `group:` principals, `kb share|unshare|shares`, shared-file lint, corpus | — | `scoutctl kb share knowledge-base/projects/agnes --with <Max>` shows the notes it would share and the copy warning; `kb shares` lists them; a private note under that folder is listed as excluded; a share above the ceiling is refused; a meeting note shares with a person and refuses `org`; an email under `sources/` refuses any share |
| A8a | Agnes | **Shared reads** (§5.1, §5.2, §5.3 reader side, §5.4, §5.5): effective scope in the indexer, `RepositoryReader.shared` with group checks, link rewrite, the three shared-with-me tools over REST, CLI and MCP, read and search-hit audit, switch, glossary, user docs page, C4 | S1a merged (corpus), Step 0 | Max's own conversation finds Jordan's shared note, is marked private, and shows *shared with you and Michal Hruška*; a link to a people note reads as a name; a member of a shared group reads it and a former member does not; an admin who is not named, a paused admin and view-as get nothing; after `unshare` and a sync, Max's next read answers `404` |
| S2a | Scout | **Reader's Scout, reading** (§7): allowlist for the shared-with-me tools, owner-only routing of shared content, citing rule and provenance lint | A8a | Max's laptop briefing cites one of Jordan's shared notes; `check-outbound` refuses it on a Slack channel |

**Milestone 2: the owner's controls.**

| # | Repo | Slice | Needs | Done when |
|---|---|---|---|---|
| A8b | Agnes | **Owner side** (§5.3 owner side, §5.6): `my_shares`, `share-reads`, `shares/stop` with the stops table and write-back job, the owner's web section | A8a | Jordan's `share-reads` shows Max's read and a search hit; after `shares stop` on the web, Michal's next read answers `404` before any sync, and the write-back commit reaches the laptop |
| S1b | Scout | **Unshare and sync** (§4, §5.6): `kb unshare` calls `shares/stop`, pull on `pending_server_commits`, the narrower-wins conflict rule, `--with-sources`, the private-flip prompt | A8b | `kb unshare` stops Max's reads at once; `--with-sources` offers the meetings that `projects/agnes` links to |

**Milestone 3: Max asks Jordan's Scout.**

| # | Repo | Slice | Needs | Done when |
|---|---|---|---|---|
| A9 | Agnes | **Answers from shared areas** (§6): consent by sharing, the restricted pass and the full pass, the shared reader in `agent_exchange` sessions, cited paths, answer-time recheck, `shared_only` mode, the flow rule, memory provenance and retirement | #5753 merged, A8a | Max asks Jordan's Scout a question answered by a shared note: the answer is sent alone and cites the note. A question that also needs Jordan's calendar is declined while his Sharing Rules do not accept Max, and waits for Jordan when they do. Jordan's `share-reads` shows the exchange |
| S2b | Scout | **Reader's Scout, asking** (§7): the ask step | A9 | Max's Scout asks Jordan's Scout and files the answer with its citations |

Agnes migrations go through the brain coordinator's queue.

## 10. Calls made in this design

These are the author's calls within Jordan's rulings, recorded so a reader can change them:

1. ~~**People only.**~~ Replaced by ruling 7: people and Agnes groups; `org` admits nobody.
2. **The ceilings stand, amended by ruling 6.** The engine's default ceilings cap what a folder, and any single note in it, can share. An owner can narrow a ceiling, not widen it. People notes are never shared; meeting and thread notes only with named people.
3. **Reading needs a private session** (now ruling 10). Shared notes are read only in the reader's own private conversations or on their own credential. That is the same boundary the owner's own reads have.
4. ~~**No owner screen to change shares.**~~ Replaced by ruling 5: Agnes may stop a share, and writes it back to the vault; widening stays in the vault.
5. **Sharing implies consent to questions** (now ruling 12), answered from the shared notes only. It does not open the owner's agent to other questions: off-scope questions are declined without the owner.
6. **`shared_only` is a new exchange mode,** the default only between an owner and a person they share with, decided by two passes (ruling 13).
7. **Read audit shows paths, not queries** (now ruling 11, search hits included). The owner sees which notes were shown, not what the reader searched for. The reader's searches are the reader's own.

## 11. Open questions

None. Answered on 31 Oct and moved to §0: the instance, and whether both readers run Scout (ruling 17); the name (ruling 19).

## 12. Not in scope

- Sharing with the whole organisation (`org`).
- Write access of any kind to another person's repository.
- Publishing outside the instance.
- Recalling copies from a reader's laptop.
- An Agnes action that widens what is shared (ruling 5).
- Agents of the owner's own that run off the laptop (Raven-Scout/Scout#550). A `delegate:*` reader there is a separate design; if Agnes ever hosts one, it gets a read-only credential scoped to the repository and a reader shaped like `RepositoryReader.shared` that drops private notes, never a PAT read as the owner.
