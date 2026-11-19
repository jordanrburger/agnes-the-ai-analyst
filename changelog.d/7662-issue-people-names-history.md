### Changed
- **Issue reports name people by their account name, and the responder history reads as sentences.** The
  Reporter column on `/admin/issues` and Assigned to my teams, "Reported by" on a report, and the responder
  history show a person's name, with their email on hover; an account without a name still shows its email.
  History lines lead with who acted ("Dana marked it waiting on the reporter", "The reporter replied · back to
  open") instead of ending in "by <email>", and an automated answer reads as where the report went. The API adds
  `created_by_name` to staff report rows and `actor_email` to responder moves; `actor` is now the name when the
  account has one.
