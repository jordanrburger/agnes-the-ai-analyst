### Changed
- **The Marketplace edit page is now React.** `/marketplace/flea/{id}/edit`
  keeps every field of the old page (title, display name with its slash
  command, short description, description, category, video, cover photo and an
  optional new bundle that creates the next version), the advisory lint
  findings and the lock while a previous edit is under review. Save lands on
  the item's detail page. Only the owner or an admin can open it; anyone else
  gets a 404. The Jinja template is removed.
