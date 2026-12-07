### Fixed
- The secret mask on conversation text sent for rating or served to admins now also hides GitHub `ghs_`, `gho_` and `github_pat_` tokens, AWS temporary `ASIA` keys, AWS and GitHub keys glued to a letter or digit, and the rest of a private key block without an end line after a line such as `...`; the store bundle scan flags the same keys.
- A store bundle scan finding, including the one kept in the audit log of a rejected upload, shows the line with each secret replaced by `<secret>` instead of the secret itself.
