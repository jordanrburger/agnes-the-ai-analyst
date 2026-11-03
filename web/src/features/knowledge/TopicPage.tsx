import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import {
  AppLink,
  FactList,
  StateView,
  StatusMark,
  type DetailHeader,
  type DetailSection,
} from '../../patterns'
import { askAgnes } from '../../patterns/askHandoff'
import type { CuratorReview } from './curatorReview'
import type { KnowledgeDecisionRow } from './decisionGroups'
import { decisionReportTarget } from './DecisionBody'
import { definitionReportTarget } from './DefinitionBody'
import { memoryReportTarget } from './MemoryBody'
import type { DefinitionRow } from './definitions'
import { knowledgeStatus } from './KnowledgeStatus'
import type { KnowledgeMemoryRow } from './memoryGroups'
import { useMemoryActions, type MemoryActions } from './memoryActions'
import { pageActions, ReportFooter, type ReportOpener } from './panelParts'
import type { ReportTarget } from './report'
import { KNOWLEDGE_PATH } from './tabs'
import { topicMark } from './topicParts'
import { familyLine, topicHref, type Disagreement, type Topic, type TopicSide } from './topics'
import { topicItemKey } from './TopicItemPanel'
import { useTopics } from './useTopics'
import './KnowledgeHome.css'

type PackageRef = { slug: string; name: string; href: string }

export function useTopicPage(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>,
  id: string,
) {
  const data = useTopics(api, bootstrap, true)
  const topic = data.topics.find((t) => t.id === id)
  const missing = !data.pending && topic === undefined
  const actions = useMemoryActions(api)
  return {
    query: {
      data: topic,
      isPending: data.pending,
      isError: data.failed || missing,
      error: missing ? new ApiError('not found', 404) : undefined,
    },
    usedFor: data.usedFor,
    actions,
    role: data.role,
    topics: data.topics,
  }
}

const topicTarget = (t: Topic): ReportTarget => {
  const def = t.definitions[0]
  if (def) return { ...definitionReportTarget(def), name: t.name }
  const dec = t.decisions[0]
  if (dec) return decisionReportTarget(dec)
  return memoryReportTarget(t.memory[0]!)
}

export function topicHeader(t: Topic, report?: ReportOpener): DetailHeader {
  const mark = topicMark(t)
  const meta = ['Topic', t.area ?? NO_AREA].filter(Boolean).join(' · ')
  return {
    title: t.name,
    subtitle: meta,
    status: mark ? knowledgeStatus(mark) : undefined,
    back: { href: KNOWLEDGE_PATH, label: 'Knowledge' },
    ...pageActions({
      onAsk: () => askAgnes(`Tell me what we know about ${t.name}.`),
      report,
      target: topicTarget(t),
      link: window.location.href,
    }),
  }
}

const selHref = (base: string, sel: string) => `${base}?sel=${encodeURIComponent(sel)}`

function sideHref(base: string, side: TopicSide): string {
  return selHref(
    base,
    side.kind === 'memory' ? topicItemKey.memory(side.id) : topicItemKey.decision(side.id),
  )
}

const OUT_OF_DATE = { tone: 'needs-you' as const, label: 'Out of date' }

function DisagreementCard({
  d,
  memory,
  decisions,
  actions,
  base,
  review,
}: {
  base: string
  d: Disagreement
  memory: readonly KnowledgeMemoryRow[]
  decisions: readonly KnowledgeDecisionRow[]
  actions: MemoryActions
  review?: CuratorReview
}) {
  const memoryOf = (side: TopicSide) =>
    side.kind === 'memory' ? memory.find((m) => m.item.id === side.id) : undefined
  const decisionOf = (side: TopicSide) =>
    side.kind === 'decision' ? decisions.find((r) => r.decision?.id === side.id) : undefined
  const a = memoryOf(d.a)
  const b = memoryOf(d.b)
  const settled = d.why === 'settled'
  const proposal =
    review?.decidable(b?.item.review_proposal_id) ?? review?.decidable(a?.item.review_proposal_id)
  const actionFor = (side: TopicSide): ReactNode => {
    if (proposal && settled)
      return side.kind === 'memory' ? (
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => review!.approve(proposal)}
          disabled={review!.busy}
        >
          Retire it
        </Button>
      ) : null
    if (proposal) return null
    if (settled) {
      if (side.kind === 'decision')
        return decisionOf(side)?.decision?.can_manage ? (
          <AppLink href={sideHref(base, side)} className="topic-conflict__act-link">
            Change the decision
          </AppLink>
        ) : null
      return b?.item.can_retire ? (
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => actions.retire(b)}
          disabled={actions.busy}
        >
          Retire it
        </Button>
      ) : null
    }
    if (!(a?.item.can_retire && b?.item.can_retire)) return null
    const other = side.id === d.a.id ? b : a
    return (
      <Button
        type="button"
        variant="secondary"
        size="small"
        onClick={() => actions.retire(other)}
        disabled={actions.busy}
      >
        Keep this one
      </Button>
    )
  }
  const sides = [d.a, d.b]
  const conflictReview = proposal && !settled
  const anyAction = conflictReview || sides.some((side) => actionFor(side) !== null)
  return (
    <div className="topic-conflict">
      <p className="topic-conflict__lead">
        {settled
          ? 'Agnes learned something the agreed decision has replaced. Agents follow the decision.'
          : 'Two things Agnes learned disagree. Agents can’t tell which one is right.'}
      </p>
      <div className="topic-conflict__pair">
        {sides.map((side) => {
          const action = actionFor(side)
          const mark = settled && side.kind === 'memory' ? OUT_OF_DATE : side.mark
          return (
            <div key={side.id} className="topic-conflict__side">
              <span className="topic-conflict__head">
                <span className="topic-conflict__kind">
                  {settled && side.kind === 'memory'
                    ? `${side.label} · ${mark?.label ?? ''}`
                    : side.label}
                </span>
              </span>
              <AppLink href={sideHref(base, side)} className="topic-conflict__title">
                {side.title}
              </AppLink>
              {side.statement && side.statement !== side.title ? (
                <span className="topic-conflict__text">{side.statement}</span>
              ) : null}
              {action ? <span className="topic-conflict__act">{action}</span> : null}
            </div>
          )
        })}
      </div>
      {conflictReview ? (
        <div className="topic-conflict__acts">
          <Button
            type="button"
            variant="secondary"
            onClick={() => review!.approve(proposal, [d.a.title, d.b.title])}
            disabled={review!.busy}
          >
            Settle the conflict
          </Button>
          <Button
            type="button"
            variant="invisible"
            onClick={() => review!.reject(proposal)}
            disabled={review!.busy}
          >
            Reject
          </Button>
        </div>
      ) : null}
      {!anyAction ? (
        <p className="topic-conflict__note">
          {settled
            ? `Agents already follow the decision. Waiting on a curator for ${b?.area ?? 'this area'} to retire the learned item.`
            : `Waiting on a curator for ${a?.area ?? b?.area ?? 'this area'} to settle it.`}
        </p>
      ) : null}
      {anyAction ? (
        <p className="topic-conflict__note">
          {settled
            ? 'You can settle this. Retiring the learned item stops agents from seeing it.'
            : conflictReview
              ? `You can settle this. Agnes proposes keeping “${proposal!.title}”; you can edit it before saving, or reject it.`
              : 'You can settle this. Keeping one retires the other, so agents stop using it.'}
        </p>
      ) : null}
    </div>
  )
}

function Row({
  href,
  title,
  detail,
  mark,
}: {
  href: string
  title: string
  detail?: string
  mark?: ReactNode
}) {
  return (
    <li className="topic-row">
      <AppLink href={href} className="topic-row__main">
        <span className="topic-row__title">{title}</span>
        {detail && detail !== title ? <span className="topic-row__detail">{detail}</span> : null}
      </AppLink>
      {mark ? <span className="topic-row__mark">{mark}</span> : null}
    </li>
  )
}

const markOf = (
  m: { tone: Parameters<typeof StatusMark>[0]['tone']; label: string } | null | undefined,
) => (m ? <StatusMark {...knowledgeStatus(m)} /> : null)

function definitionRows(base: string, defs: readonly DefinitionRow[]) {
  return (
    <ul className="topic-rows">
      {defs.map((d) => (
        <Row
          key={d.key}
          href={selHref(base, topicItemKey.definition(d.key))}
          title={d.name}
          detail={[d.kind === 'metric' ? 'Metric' : 'Term', d.glossary?.text || d.summary]
            .filter(Boolean)
            .join(' · ')}
          mark={markOf(d.status)}
        />
      ))}
    </ul>
  )
}

const decisionRows = (base: string, rows: readonly KnowledgeDecisionRow[]) => (
  <ul className="topic-rows">
    {rows.map((r) => (
      <Row
        key={r.key}
        href={selHref(base, topicItemKey.decision(r.decision?.id ?? r.key))}
        title={r.title}
        detail={[r.area ?? 'Organization-wide', r.summary].join(' · ')}
        mark={markOf(r.mark)}
      />
    ))}
  </ul>
)

const memoryRows = (
  base: string,
  rows: readonly KnowledgeMemoryRow[],
  duplicates: readonly string[],
) => (
  <ul className="topic-rows">
    {rows.map((r) => (
      <Row
        key={r.key}
        href={selHref(base, topicItemKey.memory(r.item.id))}
        title={r.title}
        detail={
          duplicates.includes(r.item.id) ? 'Says the same as the agreed decision.' : r.statement
        }
        mark={markOf(r.mark)}
      />
    ))}
  </ul>
)

const answerRows = (base: string, rows: readonly DefinitionRow[]) => (
  <ul className="topic-rows">
    {rows.map((r) => (
      <li key={r.key} className="topic-row">
        <AppLink href={selHref(base, topicItemKey.definition(r.key))} className="topic-row__main">
          <span className="topic-row__title">{r.name}</span>
          {r.summary ? <span className="topic-row__detail">{r.summary}</span> : null}
        </AppLink>
        <span className="topic-row__mark">
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => askAgnes(r.summary || r.name)}
          >
            Run in chat
          </Button>
        </span>
      </li>
    ))}
  </ul>
)

export function topicSections(
  t: Topic,
  ctx: {
    actions: MemoryActions
    report?: ReportOpener
    usedFor: (row: DefinitionRow) => PackageRef[]
    review?: CuratorReview
  },
): DetailSection[] {
  const base = topicHref(t.id)
  const target = topicTarget(t)
  const sections: DetailSection[] = []
  sections.push({
    id: 'agents-use',
    title: 'What agents use',
    frame: false,
    body: t.family ? (
      <div className="topic-uses topic-uses--none">
        <p className="topic-uses__text">{familyLine(t)}</p>
        <p className="topic-uses__from">
          Agents use each one by its own name. Open one to see what is agreed for it.
        </p>
      </div>
    ) : t.agentsUse ? (
      <div className="topic-uses">
        <p className="topic-uses__text">{t.agentsUse.text}</p>
        <p className="topic-uses__from">From {t.agentsUse.from}.</p>
        {t.agentsUse.rules.length > 0 ? (
          <ul className="topic-uses__rules">
            {t.agentsUse.rules.map((r) => (
              <li key={r.from}>
                <span>{r.text}</span>
                <span className="topic-uses__from">From {r.from}.</span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    ) : (
      <div className="topic-uses topic-uses--none">
        <p className="topic-uses__text">Nothing is agreed yet.</p>
        <p className="topic-uses__from">
          Agents use what they find and say which meaning they used.
        </p>
      </div>
    ),
  })
  if (t.disagreements.length > 0)
    sections.push({
      id: 'disagrees',
      title:
        t.disagreements.length === 1
          ? 'Something disagrees'
          : `${t.disagreements.length} things disagree`,
      frame: false,
      body: (
        <div className="topic-conflicts">
          {t.disagreements.map((d) => (
            <DisagreementCard
              key={d.key}
              d={d}
              memory={t.memory}
              decisions={t.decisions}
              actions={ctx.actions}
              base={base}
              review={ctx.review}
            />
          ))}
        </div>
      ),
    })
  if (t.definitions.length)
    sections.push({
      id: 'definitions',
      frame: false,
      title: t.family ? 'Measures' : t.definitions.length === 1 ? 'Definition' : 'Definitions',
      body: definitionRows(base, t.definitions),
    })
  if (t.decisions.length)
    sections.push({
      id: 'decisions',
      frame: false,
      title: 'Decisions',
      body: decisionRows(base, t.decisions),
    })
  if (t.memory.length)
    sections.push({
      id: 'learned',
      frame: false,
      title: 'What Agnes learned',
      body: memoryRows(base, t.memory, t.duplicates),
    })
  if (t.answers.length)
    sections.push({
      id: 'answers',
      frame: false,
      title: 'Ready answers',
      body: answerRows(base, t.answers),
    })
  const packages = [...new Map(t.definitions.flatMap(ctx.usedFor).map((p) => [p.slug, p])).values()]
  if (packages.length)
    sections.push({
      id: 'data',
      frame: false,
      title: 'Data',
      body: (
        <ul className="topic-rows">
          {packages.map((p) => (
            <Row
              key={p.slug}
              href={p.href}
              title={p.name}
              detail="Data package that uses this definition"
            />
          ))}
        </ul>
      ),
    })
  const last = sections[sections.length - 1]!
  sections[sections.length - 1] = {
    ...last,
    footer: <ReportFooter report={ctx.report} target={target} />,
  }
  return sections
}

export const NO_AREA = 'No area yet'

export function topicAside(t: Topic, all: readonly Topic[]): DetailSection[] {
  const owners = [...new Set(t.definitions.map((d) => d.owner).filter(Boolean))] as string[]
  const facts = [
    { label: 'Area', value: t.area ?? NO_AREA },
    ...(owners.length ? [{ label: 'Owner', value: owners.join(', ') }] : []),
    ...(t.aliases.length
      ? [{ label: 'Also called', value: t.aliases.slice(0, 6).join(', ') }]
      : []),
  ]
  const related = t.related.flatMap((id) => all.filter((o) => o.id === id))
  const sections: DetailSection[] = [
    { id: 'details', title: 'Details', body: <FactList facts={facts} layout="properties" /> },
  ]
  if (related.length)
    sections.push({
      id: 'related',
      title: 'Related topics',
      body: (
        <ul className="topic-links">
          {related.map((o) => (
            <li key={o.id}>
              <AppLink href={topicHref(o.id)}>{o.name}</AppLink>
            </li>
          ))}
        </ul>
      ),
    })
  return sections
}

export const TOPIC_NOT_FOUND = (
  <StateView
    state="not_found"
    message="This topic doesn’t exist anymore, or you can’t see what it gathers."
  />
)
export const TOPIC_FAILED = <StateView state="failed" message="This topic couldn’t be loaded." />
