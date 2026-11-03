# 09 — What updates or removes evidence when a source changes?

Type: research
Status: open
Blocked by: 01

## Question

For each route and kind: what happens on edit, new version, rename, unshare, trash, delete,
memory retirement and table unregistration? Ticket 01 makes reads safe the moment a source
goes away. This ticket covers what keeps stored claims correct afterwards.

Check: the hook point per source, a sweep for anchors whose source is gone, which artifact
version a claim belongs to, how `file_sha256` works for a record, and stale titles on anchors.
Also define what an anchor is in `GLOSSARY.md` terms.
