### Changed
- **The data package page is now React only.** `/catalog/p/{slug}` is served
  by the React shell, and its server-rendered twin and the `/_legacy` copy of
  it are gone. A package you have not been granted still opens the "not shared
  with you yet" page, and a draft package stays hidden from everyone but
  admins.
