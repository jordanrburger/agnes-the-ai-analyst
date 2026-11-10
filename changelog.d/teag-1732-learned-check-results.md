### Added
- **Brain › Learned shows what each waiting proposal's checks found, and stops one-click approval of the ones that failed.**
  Each proposal reads Verified, No clear gain, Failed, Queued, Checking or Couldn't check, in Review's words. Approve
  appears only on a verified proposal; the rest offer Open in Review (for someone who can open it) and Reject. Review
  drops the quick Approve on proposals whose checks failed, found no clear gain, wait for the check budget or have not
  run, and the proposal page moves Approve to ⋯ as Approve anyway, naming the check result. Needs review counts every
  waiting proposal, and both pages say Verified and Reaches; an item approved without checks reads Applied without
  checks. Behind the rollout switch `learned_check_results` (off by default). See
  [Brain](/documentation/brain).
