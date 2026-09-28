### Fixed
- **A follow-up answer no longer marks its sources "UNVERIFIED" for documents
  the same chat already verified.** The `sources` badge used to check a
  citation only against the CURRENT turn's own tool calls, so a follow-up
  that answered from context it already held — without re-running the search
  or fetch tool that first named a document — showed every such citation as
  unverified, even when it was read and confirmed earlier in the exact same
  conversation. The badge now checks a citation against this chat's tool
  activity so far, not just the one turn that wrote it, in both the live
  view and on reload. A citation naming something the chat never actually
  touched still reads as unverified.
