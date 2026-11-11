### Changed
- **Library folders open like folders, and a file's page shows the file.** The
  collection page lists its subfolders first and opens them in place, with a
  trail back up; a collection whose files all sit under one folder starts
  inside it. Search updates as you type and shows matching file names, then
  other files that mention the words. Files show their status only when they
  are not searchable yet, and their actions sit in one ⋯ menu. Add files moved
  to the page header, and files can be dropped onto the list. The file page
  shows the document itself, reads Documents / collection / folder in its trail,
  warns at the top only when the file is not searchable, and says who can see
  it through its collection as well as on its own. A collection with one file
  opens straight to that file. Files added or dropped while a folder is open
  land in that folder; a file with the same name there is replaced only after
  you confirm, and a search keeps the folder it started from as the place new
  files go. Searching from a folder says it covers the whole collection,
  and clearing it returns to the folder it started
  from. Back from a collection or a file returns to Brain → Documents with that
  collection open. "Who can see it" names the groups to people who can share,
  and tells everyone else which of their own groups gives them access.
  `GET /api/library/collections/{slug}` takes `folder` and returns `folder`,
  `folder_root`, `subfolders` and `shared_with`; the file page API adds the
  collection's access and `collection_shared_with`, the file's folder and
  `can_reingest`.
