### Changed

- **The Library's Add menu offers only what lands in the Library.** Overview offers everything the tabs offer: Build a skill and Upload files, plus Connect a data source, New data package, Add an app from a tool and Connect a tool under an "Admin" label for admins. Each tab offers only its own items, and a tab with one option shows it as a direct button. Agent items are gone (agents are created on the Agents page), Build a plugin folds into Build a skill (the builder switches type), and New folder moves to the Files tab header.
- **Header "New" and "Add" menus show each option's description under its label**, can group options under a label, and can lead each option with its kind tile, instead of hiding the description in a hover tooltip.

### Fixed

- **Link items in header New/Add menus no longer show a focus ring on hover.** They now highlight the same way button items do.
- **List page headers with two buttons no longer crush the title on phones.** The buttons move under the title when they would leave it too little room (Data packages showed one letter per line).
- **Help pages and the web guide describe the new Add menu.** They no longer send people to "+ Add → Upload a file", and the Builder link opens the skill builder instead of bouncing back to the Library.
- **The Publish apps page's empty state links to the tool catalog** ("Connect a tool") instead of "+ Connect another server" when no tool is connected yet.

### Internal

- The Postgres mutation status-parity sweep gets the same 180s timeout as its GET twin; on slow runners booting both backends alone used most of the default 60s.
