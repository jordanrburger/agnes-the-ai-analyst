### Added
- **Choose a main source of people.** In Directory > Sources an admin picks an import, API, job or SCIM source as the system of record, after a preview and a confirmation (`agnes admin directory main-source show|preview|set`, REST under `/api/admin/directory/main-source`, read and preview tools over MCP). With one set, only it and the other sources an admin added list people and decide when they leave; Okta, Google and Microsoft only pair accounts and fill empty fields. See [Sources of people](/documentation/admin-directory#sources-of-people).
- **Only in Okta, Google or Microsoft.** People only a provider knows are not listed but kept, and Review lists them with **Add to the directory** and **Ignore**; an account disabled in the provider while a source holds the person active is a notice, with or without a main source. A person you added leaves through **Mark as left**, until the main source or another import or SCIM source lists them: then that source decides, and the release is in the audit log.
- **Fields held even when empty.** Per source (unit, manager, title, name), set in the source's row menu or with `agnes admin directory source update --held-empty`; an empty value there stops the search.

### Changed
- **An empty field now means unknown.** The next source in order fills it, unless the source holds the field even when empty. An admin edit still wins.
- **A person an import or SCIM source stops listing departs with the grace period** and shows in the Departed list, instead of dropping out at once; a revert, or removing the whole source, works the same way, so the people a reverted import added stay in the Departed list until the grace period ends. Removing a SCIM source does the same for its people, while its token and SCIM users go at once. Review shows that list (**Left**) whenever People is on, also on an instance that only imports, where it was hidden until directory sync or a SCIM source was set up.
- **Without a main source, an import or SCIM source that still lists a person keeps them active.** An account disabled in Okta, Google or Microsoft no longer departs a person an import lists, and a SCIM source that ends someone's employment does not depart them while an import still lists them; Review shows the notice instead.
- **Providers are ordered in Directory > Sources**, in one list with the main source pinned on top and Okta, Google and Microsoft at the bottom.

### Removed
- `directory.sources.<provider>.rank` in `instance.yaml`; the order is kept on the source rows.
