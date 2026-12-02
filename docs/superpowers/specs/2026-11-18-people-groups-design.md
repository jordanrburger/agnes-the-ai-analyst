# Groups in People (TEAG-1705 W12)

## Intent

The People section shows who someone is, where they sit and what they own, but not which groups they are in. Groups are the access groups: those synced from Google, Okta and Microsoft, and those created in Agnes.

On 18 Nov 2026 the product owner asked for both directions:

- a person's groups;
- a group's members.

He decided on these points:

- **Where a person's groups show:** on the person card, the side panel and the person page.
- **A group page.** A click on a group opens its own page, listing the group and its members.
- **A group lens on the org chart.** Reporting Lines highlights a chosen group's members.
- **Who sees groups.** Everyone signed in sees every group; an admin can hide chosen groups from People.
- **The switch.** Everything is behind the existing `people` switch.

Today only an admin sees a group's members, under `/api/admin/groups/*`. The sharing picker shows group names, without members. So this is a new disclosure that the owner approved.

## Calls made in the design (awaiting the owner's confirmation)

1. **The Everyone group is never shown.** Everyone is in it, so it says nothing.
2. **The super-admin group is shown only to super admins,** as on the admin pages today (`_hidden_from_viewer` in `app/api/access.py`).
3. **The Admin group is shown.** It tells people whom to ask.
4. **A new instance key `people.unlisted_groups`** holds the groups an admin hides from People, as group ids or exact names, edited as chips in Instance settings.
   - The existing `people.hidden_groups` is different: it hides the *members* of a group from People, for example external guests. The two keys must not be confused, and the docs say so side by side.

## Calls made after the builder check (awaiting confirmation)

5. **The "card".** It means the side panel, the person page and the hover preview card in the People list (`PersonCardPreview`).
   - The hover card shows up to three group chips and "+N".
   - Org chart nodes show no groups; the "Group" lens covers the chart.
   - Search rows and tree nodes get no `groups` field. The hover card reads the person's groups from the `/person` answer it loads, or one batched lookup, never one query per group.
6. **Groups that guard internal data are treated like the Super Admin group.** These are the groups `is_protected_group` (`app/auth/super_admin.py`) marks while super-admin mode is on:
   - the Admin and Super Admin groups;
   - every group granted transcript access, audit-log access or memory-domain curation.

   Only a super admin sees them in People, exactly as on the admin pages. Otherwise People would tell everyone who can read other people's transcripts. Outside super-admin mode nothing is protected, so the Admin group is shown, as in call 3.
7. **Never shown in People:**
   - Everyone;
   - each service account's own group (`own_group_name`) and groups owned by a service account, because they would list integration names.

   Groups an admin owns are ordinary groups and are shown. A group whose members are all left out by `people.hidden_groups` is shown with zero members.
8. **Who sees an unlisted group.** `people.unlisted_groups` applies to everyone, members included: a member does not see the group on their own card. An admin with admin rights active sees unlisted groups in People with the mark "Unlisted", so they can check the setting. Every other viewer gets `404 people_group_not_found`.
9. **Super Admin membership** is the same set and the same viewer check the admin pages use: `super_admin_count` and super admins listed in configuration. So the card and the group page agree.

## Goals

- **A person's groups.** `DirectoryPerson` (`app/api/directory.py`) gets `groups`, a list of `{id, label, origin}`. It is filled in `src/people/cards.py` `enrich` and listed in `PEOPLE_ONLY_PERSON_FIELDS`.
  - **`label`** comes from `group_labels.display_name`, so Okta and Entra groups show their names, not `okta:<id>`.
  - **`origin`** is one of `google`, `okta`, `microsoft`, `keboola` or `agnes`. It is derived from `created_by` and the name prefix, because groups have no origin column.
  - **What is left out:** unlisted and system-excluded groups.
  - **Accounts outside the directory:** a person with an account but no directory row still gets their groups, because membership is per account.
- **A group's members.** Two new routes behind the `people` gate, open to anyone signed in, each with its audit posture:
  - **`GET /api/directory/groups?q=`** lists the visible groups with `label`, `origin`, `description` and `member_count`.
  - **`GET /api/directory/groups/{id}`** returns the group and its members, 100 at a time. Each member is a person row shaped like a search row:
    - name, title, unit, `status`, `has_photo`;
    - `in_directory`, false for an account the directory does not know.
  - **Who is left out of members and counts:**
    - members of `people.hidden_groups`;
    - deactivated accounts.
  - **Groups that cannot be read:** an unlisted group, a system-excluded group and an unknown id all answer `404 people_group_not_found`, so the hidden ones cannot be probed.
- **The org chart lens.** `GET /api/directory/reporting-lines` takes `highlight=access_group` with an `access_group=<id>`. It is computed in `src/people/tree.py` `_highlight` from the group's active member ids, mapped to person nodes, and uses the existing counts and reveal. On the web the lens has its own URL parameter (`access_group`), because `?group=` already means the People view.
- **The web.**
  - **A "Groups" row of chips** on the person card, the side panel (`PersonPanel.tsx`, after Capabilities) and the person page (`PersonSections.tsx`). Each chip links to the group page.
  - **Two new routes:**
    - `/people/groups` lists the groups, with a search box;
    - `/people/groups/$id` shows the group and its members as People rows.
  - **The org chart picker.** A "Group" lens with a group picker in the Reporting Lines controls.
  - **Layout.** Built from the pattern archetypes and slots in `web/src/patterns/`.
- **The other surfaces.**
  - **CLI:** `agnes directory groups [--q]` and `agnes directory group <id-or-name>`.
  - **MCP:** `directory_groups` and `directory_group` in the People tool group, hidden while `people` is off.
  - **Instance settings:** `people.unlisted_groups` in `app/api/server_config_layout.py` and `app/api/admin.py`, shown only with `features.people` on, next to `people.hidden_groups`.
- **Docs.**
  - `app/user_docs/people.md`: what groups show and who sees them.
  - The admin settings docs, with both group keys explained side by side.
  - `docs/CONFIGURATION.md`, `docs/api-reference.md`, `GLOSSARY.md` for "group" as People shows it, the C4 People component, and a changelog fragment.

## Non-goals

- No change to group membership, group sync or what a group grants.
- No group editing from People; the admin group pages stay where they are.
- Agents are not group members, so no agent rows.

## Anti-goals

- **An unlisted group leaks** through any surface: card, panel, page, search, lens, CLI, MCP, a count or a 404 versus 403 difference.
- **A member of `people.hidden_groups` appears** in a group's member list or count.
- **A person card gets noticeably slower.** The groups for a card come from one query per card (`list_groups_with_meta_for_user`), not one per group.

## Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | New read-only People routes, plus a `groups` field on the card. | Clean gates: People reads stay People reads. One more route family. | **Chosen** |
| B | Open the admin group routes to everyone. | They carry management fields and admin semantics, and every gate and audit posture would have to split per field. | Rejected |
| C | Model groups as a second unit tree in the directory. | Groups are not a hierarchy, and it duplicates the unit machinery. | Rejected |

## Constraints

- **CLAUDE.md rules.** No comments in code. Every route gets an explicit authorization and audit posture. REST, CLI, MCP and docs change in one PR. The words come from the glossary.
- **Tests.**
  - A person's groups on the card.
  - An unlisted group invisible everywhere: card, list, page 404, lens, MCP.
  - A `hidden_groups` member left out of members and counts.
  - The super-admin group visible only to a super admin.
  - The Everyone group never shown.
  - The lens counts.

## Left to the builder

- The response model names.
- How a group page pages its members on the web.
- The exact placement of the chips inside the existing sections.
