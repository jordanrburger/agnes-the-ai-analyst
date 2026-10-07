### Fixed
- **An Admin opening someone else's private artifact link no longer loops
  between the artifact host and the access-request page.** The main origin
  decided access with the Admin override while the artifact host (which never
  grants Admin access to author content) did not, so each side sent the Admin
  to the other. The access-request page, request eligibility and the sign-in
  handoff now judge reader-host access the same way the artifact host does: an
  Admin without a grant sees the normal "Request access" form, while an Admin
  who owns or was granted the artifact still opens it. The access page also
  refuses to redirect back to the artifact host more than once a minute per
  link, so a future disagreement shows an error instead of a redirect loop.
