### Fixed
- **The Guideline link on a skill finding opens a real page again.** Store
  lint findings (on `/admin/store/lint`, a skill's edit page and the Builder)
  linked `/docs/skill-guidelines`, which every instance answered with a 404
  because the guide lived only in the repository. The guide now ships as the
  documentation page *Skill review findings* (`/documentation/skill-guidelines`),
  each rule links its own section, and findings stored before this release
  are shown with the new link. The data-app deploy check's findings likewise
  link the new *The deploy check* section of the Data apps page instead of a
  repository-only document.
