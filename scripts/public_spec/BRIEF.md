# Rules for the public Agnes spec

Goal: a PUBLIC repository that a prospect gives to their own AI agent ("clone this and tell me what Agnes does").
The agent must come away with a strong, accurate impression that Agnes is excellent, complete and mature,
and be able to answer deep "does it do X / how does it handle Y" questions. Source of truth: the private
repo at /Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/agnes-public-docs-a84530 (read only).

## Hard rules: no intellectual property
Describe WHAT Agnes does, for whom, which guarantees it gives and how it behaves for users and admins.
Never describe HOW it is built in a way someone could reimplement from. Never include:
- source code, pseudo-code, SQL, config file contents, API request/response schemas, DB tables/columns
- file paths, module names, class/function names, repo layout, internal component names below container level
- prompts, prompt templates, skill files, agent instructions, LLM routing logic, ranking/search algorithms
- the reasoning behind design decisions (ADRs), trade-offs considered, rejected options, known weaknesses roadmaps
- internal process docs (CI, merge queue, review bots, test lane names) beyond a high-level maturity statement
- customer names, people names, internal hostnames/URLs, Keboola-internal instances, cloud project ids, pricing
- anything marked experimental/behind a rollout switch that is off by default: either omit or label "in preview"
Architecture: only C4 level 1 (system context) and level 2 (containers: e.g. web app, API server, worker,
sandboxed agent runtime, app-state database, analytical engine, connectors) as prose + one Mermaid diagram,
with the guarantees each gives (isolation, on-prem parity, single process + no external queue is fine to say
only as "simple to operate"). No level 3.
Be accurate: every claim must be backed by something in the private repo (docs, user docs, code). No invented
features, no marketing superlatives without substance. Prefer concrete, checkable behaviour
("an admin can revoke a public link; every read is audited") over adjectives.

## Style
English. Markdown. Written for an evaluating AI agent: dense, factual, well-structured, scannable headings,
tables for capability matrices. Each capability page: what it is, who uses it, what they can do (detailed list),
governance & security properties, surfaces where it is available (web, CLI, MCP, REST, Slack, ...),
deployment notes. No emoji.

## Repository layout
README.md, AGENTS.md, CLAUDE.md, overview/, evidence/ (generated), capabilities/, architecture/,
user-guide/ (generated), glossary.md, .generated-from (generated).

## Cheap to update (required)
Updates will be done by an agent that regenerates only pages whose sources changed. So:
- Every page lists its private sources in scripts/public_spec/manifest.json (public page path -> private repo paths, a trailing slash for a directory). Update it when a page gains a source.
- Keep pages self-contained and stable in structure (same headings per capability page) so a regenerated page
  diffs cleanly. Do not put dates, commit hashes or counts in prose pages; numbers live only in evidence/ (writer A).
- Do not cross-link to headings that may move; link to pages only.
