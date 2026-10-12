### Fixed
- Pages that show an admin the setup progress (`/chat` among them) no longer load group members and package subscribers once per data-package grant. On an instance with a few hundred grants that loop took about three seconds of every such page load for an admin; the members and subscribers now come from one query each.
