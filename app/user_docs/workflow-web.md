---
title: Web pages for workflow agents
summary: Let a workflow read public web pages from domains you name and hand them to an agent, and see how reads are limited and disclosed.
section: Building with Agnes
order: 42
requires: workflow_web_reads
---

An agent step in a [workflow](/documentation/workflows) cannot browse. When it needs a public web page, a step before
it reads the page and hands the text over as the agent step's `input`. {{ brand }} has no web search: you name the
pages.

## Allow a domain

A `web_domain` binding names a site the workflow may read. It is a plain lowercase host, `kviff.com`, or `*.kviff.com`
for its subdomains (not the bare domain). A wildcard that could cover a whole registry, such as `*.co.uk`, `*.co.at` or `*.example.cz`, is refused; write `*.example.co.uk` or the exact host. The `web.fetch` step lists the bindings it may use:

```yaml
bindings:
  site: {web_domain: "example.com"}
do:
  - pages:
      call: web.fetch
      input:
        domains: [$bindings.site]
        urls: ["https://example.com/partners", "https://example.com/press"]
  - summary:
      agent: $bindings.analyst
      task: "Who are the partners?"
      input: {pages: $pages.output.results}
      output_schema: {summary: string}
```

- `urls` has one to five addresses. Each is written in the workflow, or is exactly a link an earlier `web.fetch` step
  returned (`$pages.output.results[0].links[2].url`). A page address can never be built from a query result, an email or
  an agent's answer.
- Only `https` on the normal port is read, with no user name in the address and no IP address. A redirect that leaves
  the allowed domains is refused.
- Pages are read without cookies or any sign-in. Only HTML, plain text and JSON are read, at most 2 MB and 10 seconds
  per page, and a run reads at most 50 pages.
- Each page comes back with its title, its text (the first 20,000 characters), the links to the same site and the time it
  was read. A page that fails is reported as an error entry; if every page fails the step fails.
- A test run reads the live pages.

## What this means for approvals

Text from a web page is not trusted: it may try to tell the agent what to do. So a workflow that reads web pages needs a
person's approval (`approval: person`) on every step that writes outside it, such as an email or an artifact update. An
approval by an agent is not enough. Web pages may reach an artifact or an email, after you acknowledge the pair when you
activate the workflow; they may not reach a Slack channel or a Jira project.
