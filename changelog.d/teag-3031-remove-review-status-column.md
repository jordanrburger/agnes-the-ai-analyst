### Removed
- **The `review_status_column` switch is gone; the Review list always shows one Status per proposal.** It has been on by default since 2026-11-04. The old Check and Next step columns are removed, and a `features.review_status_column` left in `instance.yaml` or the overlay is ignored.

### Fixed
- **Review's Check filter finds a memory proposal under the check its row shows.** A memory proposal filed because an applied item's check stopped passing is under **Failed**, and one waiting for a person for another reason under **Couldn't check**, so the admin overview's **Couldn't check** link, the filter counts and the next proposal after a decision agree with the list.
