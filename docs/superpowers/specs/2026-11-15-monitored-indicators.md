# Monitored indicators: shared priorities across Home and MCP

Status: product scope confirmed; implementation in progress.

Owner: Renat Magadiev. Tracking: [TEAG-1989](https://linear.app/keboola/issue/TEAG-1989).

## Outcome

A person tells Agnes what matters to them and can follow a shared set of
indicators. Agnes evaluates them on a schedule, interprets the numbers using
business context, and records what deserves attention. Home, chat and an
external agent using MCP consume the same saved assessment. Financial
Intelligence is the first use of this general capability.

## Confirmed product decisions

1. A person can follow shared sets and add personal indicators. A shared set
   has an accountable owner and a group audience. Following a set never
   grants access to its sources.
2. An indicator references an existing metric definition or a numeric feed
   from a report or Artifact. It does not create a second metric definition.
   Documents and messages may provide explanatory context; extracting the
   numeric value from them is outside this delivery.
3. Chat or an external agent can create an indicator and start monitoring it
   immediately. The definition remains visibly unverified until the existing
   human approval process approves it. Verification does not establish good
   business performance.
4. The evaluator judges importance from broader context on each run, rather
   than a fixed threshold. A fall in margin caused by an approved campaign
   can mean something different from the same fall caused by unexpected
   costs. Measurements and interpretation have distinct provenance.
5. Agnes is the default evaluator; the owner can choose another permitted
   agent. A shared set has one common assessment using only context available
   to its entire audience. Personal monitoring can use its owner's context.
6. Monitoring has an editable cadence, daily by default, and Evaluate now.
   Home and MCP return the saved result, its age and sources. Reading a
   result does not synchronously start another analysis.
7. A continuing concern is one finding updated across evaluations. Each
   follower can acknowledge or snooze it. Acknowledgement does not resolve
   the business concern or acknowledge it for colleagues. A material change
   can make it new again; the evaluator explains that change.
8. MCP supports the full management flow on the person's instruction. Its
   startup guidance and initial context expose followed priorities and new
   findings so an external agent can mention them during its next interaction
   with Agnes, even when the main question concerns something else. The
   external client need not wake outside an active interaction.
9. Home shows value, trend, available plan and prior-period comparisons,
   verification, and findings needing attention. Basic actions are available
   there; complex setup uses chat or MCP. The screenshot is a behavior
   reference; existing Agnes patterns determine the styling.
   The existing **Your numbers** grid is the single numbers surface. Matching
   sources are shown once. Existing and future pins automatically start personal
   monitoring; unpinning stops it. Home and MCP use the same personal choice.
   Findings appear through the existing Inbox and Your day, with authorized
   monitoring detail and revision-specific acknowledgement or snooze.
10. Missing plan or context, stale data, inaccessible sources and failed
    evaluation remain explicit. They never become an invented plan, zero,
    verified number or all-clear assessment.

## Existing capabilities and boundaries

Inspected base: `df32361425213cec9f650003eb1c2f2efa2f7f13`.

- [Home](../../../app/user_docs/home.md) already supports personal pins,
  metric values, trends and Ask why. With the confirmed monitoring behavior,
  existing and future pins also select personal monitoring, and unpinning stops it.
- [Metric-number reads](../../../app/services/home_metric_numbers.py) use
  the reader's normal access. Shared assessment additionally needs a value
  safe for the whole audience; table access alone does not establish
  identical row-level visibility.
- [Scheduled agents](../../../app/api/agent_schedules.py) execute as their
  owner. Sharing an agent does not publish its owner's private results.
  Unchanged dispatch cannot enforce common context.
- [Run reports](../../../src/agent_runs.py) distinguish findings from runtime
  failures. A successful evaluation can report a business concern; a later
  successful execution does not itself resolve the concern.
- [MCP](../../../app/api/mcp/foundation_tools.py) supplies server instructions
  and initial server information. Discovery belongs there, but the server
  cannot force every external client to follow instructions or speak.
  Acceptance must demonstrate a supported real client.
- [Access policies](../../../src/access_policy.py) refuse multi-person
  principals where no single row-policy identity can be bound. The current
  refusal was verified with
  `tests/test_access_policy_resolver.py::TestSessionPrincipalUnresolvable`:
  one test passed. This proves the current boundary, not the new feature.

## Technical design and delivery

These documents refine one feature and one ticket. Delivery owners maintain
their interfaces together during implementation:

- [Runtime and authorization](2026-11-15-monitored-indicators-runtime.md).
- [Home, REST, CLI and MCP](2026-11-15-monitored-indicators-surfaces.md).
- [State and implementation plan](../plans/2026-11-15-monitored-indicators.md).

New application state is Postgres-only. Source access uses a restricted
execution identity and existing enforcement paths; a prompt telling an
owner-scoped agent to ignore private data is insufficient. Common values
that cannot be established safely fail with an actionable reason. Current
access is rechecked before evaluation, publication and saved-content reads.

One rollout switch, `monitored_indicators`, gates every new surface and job,
default off, following CONTRIBUTING's registry and lifecycle rules. Existing
pins and agent schedules retain their current contracts and consent rules.

The same feature uses portable Postgres, coordination, worker and model
interfaces on managed and on-prem instances. No new provider service,
environment variable or telemetry export is needed.

## Acceptance boundary

Completion requires real scheduled and manual evaluation, shared and personal
isolation, live revocation, durable findings, acknowledgement and snooze,
truthful unavailable states, Home actions and independent external-agent
discovery. Schema validation does not establish assessment truth. Evidence
and the immutable candidate revision belong on the ticket.

Outside this delivery: the whole financial workflow, document-extracted
numeric values, a complete manual configuration editor and waking an external
agent outside an active interaction.

Delivery includes verification, a pull request, resolution of Devin's review,
deployment and verification on the operator's own dev instance, then deployment
and enablement on its own production instance. Other instances are outside this
deployment authorization. Current workflows and the owning infrastructure
repository determine how each instance receives the immutable verified build.
