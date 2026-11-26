### Added
- **Company memory is written up as Brain Pages.** Behind the new `brain_pages` switch (off by default), the Agnes
  Brain identity (`brain@system.local`) writes plain-prose pages in Artifacts: one Brain Space for each Brain
  (`Brain · Company`, or `Brain · <memory domain>` for a domain shared with groups) with an automatic index grouped by
  memory domain or function, and in it one Brain Page for each subject that at least 3 memory items cover (fewer when
  one is a procedure), as a Markdown page with a short "In short", links to tables, data sources, skills and artifacts
  it finds, and the disagreement and who said what where people differ. A memory item in two domains shows in both
  Brains. Subjects aim for about 5 to 20 facts, are named in plain business words and are
  grouped by memory domain or business function. A draft that leaves a fact out or blends a disagreement gets one
  repair round before Agnes falls back to a plain list of the facts. A page is rewritten only when its memory changes.
  Needs Postgres.
- **Source notes.** A margin dot beside each sentence opens a card with who said it and when
  (`GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}`); their own words (`their_words`) show only to
  Domain Owners of the item's domain and admins, and the link to the conversation only to people who may open it; a fact
  added without words (from a Memory Note) still shows who and when. Dots sit in a margin kept on the page's text
  column, so they never cover text at any width. The
  page's sentences come from `GET /api/brain-pages/pages/{artifact_id}/sentences?revision=`. Opening a card is audited as `memory.evidence_opened`.
- **Brain menu.** While `brain_pages` is on, **Brain** opens the Brain list in Artifacts (`/artifacts?origin=brain`);
  off, it opens Brain as before. Global search shows a "Brain" group.
- **Comments are decided by Agnes.** Any comment on a Brain Space or Brain Page goes through one classifier
  (purpose `brain_pages_comment`): a correction of one or more items, new knowledge, a request to reorganise, or
  nothing. Agnes answers once in the thread. Domain Owners and admins get the open suggestions on a page they may decide
  (`GET /api/brain-pages/pages/{artifact_id}/suggestions`) and accept or reject each beside the page; organisation
  hits of `knowledge_search` carry `page_url`.
- **Check by a stronger model, on demand.** The `brain-pages-audit` job (not scheduled; run it with
  `agnes admin jobs enqueue brain-pages-audit`) re-reads a sample of pages against their memory
  with the instance's Opus model, rewrites pages with problems and exports the error rate as
  `brain_pages_audit_daily`. Pages are written and checked by the model in the new live setting
  `corporate_memory_v2.brain_pages_model` (blank: the standard Sonnet).
- **Rebuild payload.** `agnes admin jobs enqueue brain-pages-sync --payload '{"reset": true}'` trashes every Brain
  artifact and forgets Brain state (the audit run history stays) so the next sync rebuilds all pages. An instance
  that ran the earlier Brain pages build must run it once after upgrading.
- **Brain pages are their own kind of artifact.** They have origin `brain`, set by the server only (ordinary create and
  archive import refuse it with `origin_not_allowed`), and are left out of the ordinary artifact list and search;
  `GET /api/artifacts?origin=brain` lists those the caller may read; a search through the MCP tool `artifact_list` or
  `agnes artifact list` adds the matching ones you may read, labelled `brain`. Their sharing shows the Brain's audience
  (Everyone for Company, the domain's groups for a domain Brain). Only Agnes Brain changes their content (others get
  `403 brain_page_read_only`), and while `brain_pages` is off they are not readable.
- **Access follows the Brain live.** Company pages are readable by any signed-in person (not service accounts), a domain
  Brain's pages by the people who receive that memory domain (admins read only), and agents read with the caller's
  rights within the agent's memory-domain scope. Any change to a domain's grants closes its pages, and the Company
  pages that show its facts, in the same request until the next sync reopens them for the new reach. Earlier versions of a page stay readable only while every fact on
  them is still active and in that Brain; otherwise only Domain Owners and admins, wherever a version can be read.
- **Preview pictures are not made for Brain pages.**
