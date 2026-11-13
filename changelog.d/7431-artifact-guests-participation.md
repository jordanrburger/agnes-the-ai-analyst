### Added
- **Invited guests read and comment on their artifact, behind the `artifact_guests` switch (off by default).** A
  guest signed in on the reader host reads that one artifact with their own role, never more: a guest Reader
  reads it and its comments, a guest Commenter also comments, replies and sends form answers. Comments show
  the guest's name marked "(guest)", guests see the discussion as the artifact's comment visibility setting
  says, and they cannot mention people or attach images. Guest reads are recorded under their name for
  Editors. Removing a guest refuses a comment they were still sending. Postgres only.
