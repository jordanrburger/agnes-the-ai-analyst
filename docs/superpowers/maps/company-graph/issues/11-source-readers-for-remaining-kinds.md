# 11 — Does each remaining source kind have a read rule an anchor can use?

Type: research
Status: open
Blocked by: 01

## Question

Ticket 01 relies on each kind answering "which of these may this caller read?", for people, agents
and admins alike. It confirmed this far enough for artifacts, tables and memory. For metrics,
semantic relationships, plugins, skills, agents, people and groups: what is the rule, can it return a
set cheaply, and does it fail closed? A kind with no such rule is out of the record route until it
has one.

Also compose memory's rule with its SharePoint dependency check
(`src/sharepoint_access/dependencies.py`).
