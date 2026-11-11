### Changed
- **Library folders open like folders, and a file's page shows the file.** The
  collection page lists its subfolders first and opens them in place, with a
  trail back up; a collection whose files all sit under one folder starts
  inside it. Search updates as you type and shows matching file names, then
  other files that mention the words. Files show their status only when they
  are not searchable yet, and their actions sit in one ⋯ menu. Add files moved
  to the page header, and files can be dropped onto the list. The file page
  shows the document itself, reads Library / collection / folder in its trail,
  warns at the top only when the file is not searchable, and says who can see
  it through its collection as well as on its own. A collection with one file
  opens straight to that file. `GET /api/library/collections/{slug}` takes
  `folder` and returns `folder`, `folder_root` and `subfolders`; the file page
  API adds the collection's access, the file's folder and `can_reingest`.
