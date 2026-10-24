### Changed
- **A person's page answers "what can they see".** `/admin/users/{id}` gains
  **What their Library shows** (each item with the groups that bring it and whether
  it is Automatic, in their Library or Optional, plus the packages not shared with
  them) and **View a page as them** in its ⋯ menu. Links to the old person view of
  Access (`/admin/access?lens=simulate`, `?by=person`, `?user=`) now open
  `/admin/users[/<id>]`, and leaving a view-as session returns to the person's page.
