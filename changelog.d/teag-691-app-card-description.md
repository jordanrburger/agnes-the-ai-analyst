### Fixed
- **App cards show the description's text intact again.** The Apps list and
  the app rows among Artifacts removed every underscore, asterisk, backtick,
  `>` and `~` from a description, so `sales_by_region` read `salesbyregion`
  and `revenue > 5` read `revenue 5`. Only Markdown formatting is removed now;
  the text keeps its characters.
