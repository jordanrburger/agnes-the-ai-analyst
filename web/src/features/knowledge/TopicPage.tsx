import { Button, ButtonInline, Collapsible } from '@keboola/design'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import { currentBrand, useBrand } from '../../brand'
import {
  AppLink,
  FactList,
  StateView,
  StatusMark,
  shortDate,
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
import { layerOf, type KnowledgeMemoryRow } from './memoryGroups'
import { useMemoryActions, type MemoryActions } from './memoryActions'
import { pageActions, ReportFooter, type ReportOpener } from './panelParts'
import type { ReportTarget } from './report'
import { KNOWLEDGE_PATH } from './tabs'
import { topicMark } from './topicParts'
import {
  familyLine,
  topicHref,
  topicOwners,
  type Disagreement,
  type Topic,
  type TopicSide,
  type UseSource,
} from './topics'
import { topicItemKey } from './TopicItemPanel'
import { useTopics } from './useTopics'
import { subjectHref } from './KnowledgeNav'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralWord } from '../../patterns/pluralize'

type PackageRef = { slug: string; name: string; href: string }

export function useTopicPage(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>,
  id: string,
) {
  const data = useTopics(api, bootstrap, true)
  const topic = data.topics.find((t) => t.id === id)
  const missing = !data.pending && !data.failed && topic === undefined
  const actions = useMemoryActions(api)
  return {
    query: {
      data: topic,
      isPending: data.pending,
      isError: data.failed || missing,
      error: missing ? new ApiError('not found', 404) : undefined,
      refetch: data.retry,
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

export function agreedLine(t: Topic): string | null {
  const use = t.agentsUse
  if (!use?.agreed || !use.by) return null
  const on = use.on ? new Date(use.on) : null
  return on && !Number.isNaN(on.getTime())
    ? `Agreed by ${use.by} on ${shortDate(on)}`
    : `Agreed by ${use.by}`
}

export function recordDecisionHref(t: Pick<Topic, 'area' | 'name' | 'id'>): string {
  const params = new URLSearchParams({ about: t.name, topic: t.id })
  if (t.area) params.set('area', t.area)
  return `/decisions/new?${params.toString()}`
}

export function topicHeader(
  t: Topic,
  report?: ReportOpener,
  opts: { canRecord?: boolean } = {},
): DetailHeader {
  const mark = topicMark(t)
  const owners = topicOwners(t)
  const meta = [agreedLine(t), owners.length ? `Owner ${owners.join(', ')}` : null]
    .filter(Boolean)
    .join(' · ')
  return {
    title: t.name,
    subtitle: meta,
    status: mark ? knowledgeStatus(mark) : undefined,
    back: { href: KNOWLEDGE_PATH, label: 'Brain' },
    crumbs: t.area ? [{ href: subjectHref(t.area), label: t.area }] : undefined,
    ...pageActions({
      onAsk: () => askAgnes(`Tell me what we know about ${t.name}.`),
      report,
      target: topicTarget(t),
      link: window.location.href,
      menu: opts.canRecord ? [{ label: 'Record a decision', href: recordDecisionHref(t) }] : [],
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
  const brand = useBrand()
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
          ? `${brand.full} learned something the agreed decision has replaced. Agents follow the decision.`
          : `Two things ${brand.full} learned disagree. Agents can’t tell which one is right.`}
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
            ? `Agents already follow the decision. Waiting on a domain owner for ${b?.area ?? 'this domain'} to retire the learned item.`
            : `Waiting on a domain owner for ${a?.area ?? b?.area ?? 'this domain'} to settle it.`}
        </p>
      ) : null}
      {anyAction ? (
        <p className="topic-conflict__note">
          {settled
            ? 'Retire the learned item and agents stop using it.'
            : conflictReview
              ? `${brand.full} proposes keeping “${proposal!.title}”.`
              : 'Keep one and the other is retired.'}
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
  note,
}: {
  href: string
  title: string
  detail?: string
  mark?: ReactNode
  note?: string
}) {
  return (
    <li className="topic-row">
      <AppLink href={href} className="topic-row__main">
        <span className="topic-row__title">{title}</span>
        {detail && detail !== title ? <span className="topic-row__detail">{detail}</span> : null}
      </AppLink>
      {note ? <span className="topic-row__note">{note}</span> : null}
      {mark ? <span className="topic-row__mark">{mark}</span> : null}
    </li>
  )
}

const SOURCE_NOTE = 'Used by agents'

const markOf = (
  m: { tone: Parameters<typeof StatusMark>[0]['tone']; label: string } | null | undefined,
) => (m ? <StatusMark {...knowledgeStatus(m)} /> : null)

function definitionRows(
  base: string,
  defs: readonly DefinitionRow[],
  sources: ReadonlySet<string>,
) {
  return (
    <ul className="topic-rows">
      {defs.map((d) => {
        const sel = topicItemKey.definition(d.key)
        const source = sources.has(sel)
        return (
          <Row
            key={d.key}
            href={selHref(base, sel)}
            title={d.name}
            detail={
              source
                ? undefined
                : [d.kind === 'metric' ? 'Metric' : 'Term', d.glossary?.text || d.summary]
                    .filter(Boolean)
                    .join(' · ')
            }
            note={source ? SOURCE_NOTE : undefined}
            mark={markOf(d.status)}
          />
        )
      })}
    </ul>
  )
}

const decisionRows = (
  base: string,
  rows: readonly KnowledgeDecisionRow[],
  sources: ReadonlySet<string>,
) => (
  <ul className="topic-rows">
    {rows.map((r) => {
      const sel = topicItemKey.decision(r.decision?.id ?? r.key)
      const source = sources.has(sel)
      return (
        <Row
          key={r.key}
          href={selHref(base, sel)}
          title={r.title}
          detail={source ? undefined : [r.area ?? 'Organization-wide', r.summary].join(' · ')}
          note={source ? SOURCE_NOTE : undefined}
          mark={markOf(r.mark)}
        />
      )
    })}
  </ul>
)

const memoryRow = (base: string, r: KnowledgeMemoryRow, detail: string) => (
  <Row
    key={r.key}
    href={selHref(base, topicItemKey.memory(r.item.id))}
    title={r.title}
    detail={detail}
    note={layerOf(r.item)}
    mark={markOf(r.mark)}
  />
)

function memoryRows(
  base: string,
  rows: readonly KnowledgeMemoryRow[],
  duplicates: readonly string[],
) {
  const plain = rows.filter((r) => !duplicates.includes(r.item.id))
  const dups = rows.filter((r) => duplicates.includes(r.item.id))
  return (
    <>
      {plain.length > 0 ? (
        <ul className="topic-rows">{plain.map((r) => memoryRow(base, r, r.statement))}</ul>
      ) : null}
      {dups.length > 0 ? (
        <Collapsible className="topic-fold">
          <Collapsible.Trigger asChild>
            <ButtonInline>
              {`${formatNumber(dups.length)} ${pluralWord(dups.length, 'says', 'say')} the same as an agreed decision`}
            </ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content>
            <ul className="topic-rows">
              {dups.map((r) => memoryRow(base, r, 'Says the same as the agreed decision.'))}
            </ul>
          </Collapsible.Content>
        </Collapsible>
      ) : null}
    </>
  )
}

function SourceChips({ base, sources }: { base: string; sources: readonly UseSource[] }) {
  return (
    <span className="topic-uses__chips">
      {sources.map((src) => (
        <AppLink key={src.sel} href={selHref(base, src.sel)} className="topic-uses__chip">
          {src.name}
        </AppLink>
      ))}
    </span>
  )
}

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
  const use = t.agentsUse
  const sources = new Set<string>(
    use?.agreed ? [use.source.sel, ...use.rules.map((r) => r.source.sel)] : [],
  )
  sections.push({
    id: 'agents-use',
    title: use && !use.agreed ? 'What agents use · Not agreed yet' : 'What agents use',
    frame: false,
    body: t.family ? (
      <div className="topic-uses topic-uses--none">
        <p className="topic-uses__text">{familyLine(t)}</p>
        <p className="topic-uses__from">
          Agents use each one by its own name. Open one to see what is agreed for it.
        </p>
      </div>
    ) : use ? (
      <div className={use.agreed ? 'topic-uses' : 'topic-uses topic-uses--none'}>
        <p className="topic-uses__text">{use.text}</p>
        {use.rules.length > 0 ? (
          <ul className="topic-uses__rules">
            {use.rules.map((r) => (
              <li key={r.source.sel}>{r.text}</li>
            ))}
          </ul>
        ) : null}
        <p className="topic-uses__from">
          From <SourceChips base={base} sources={[use.source, ...use.rules.map((r) => r.source)]} />
          {use.agreed ? null : <span> Nobody has agreed it yet.</span>}
        </p>
        <p className="topic-uses__bind">
          {use.agreed
            ? 'Binding. Agents follow this over what they learned, and cite it.'
            : 'Agents use this for now and say it is not agreed yet.'}
        </p>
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
      title: t.disagreements.some((d) => d.why === 'conflict')
        ? 'Two meanings in use'
        : 'Out of date',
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
      title: t.family ? 'Measures' : pluralWord(t.definitions.length, 'Definition'),
      body: definitionRows(base, t.definitions, sources),
    })
  if (t.decisions.length)
    sections.push({
      id: 'decisions',
      frame: false,
      title: 'Decisions',
      body: decisionRows(base, t.decisions, sources),
    })
  const inCard = new Set(t.disagreements.flatMap((d) => [d.a.id, d.b.id]))
  const learned = t.memory.filter((m) => !inCard.has(m.item.id))
  if (learned.length)
    sections.push({
      id: 'learned',
      frame: false,
      title: `What ${currentBrand().full} learned`,
      body: memoryRows(base, learned, t.duplicates),
    })
  if (t.answers.length)
    sections.push({
      id: 'answers',
      frame: false,
      title: 'Certified queries',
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
            <Row key={p.slug} href={p.href} title={p.name} detail="Data package" />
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

export const NO_AREA = '—'

export function topicAside(t: Topic, all: readonly Topic[]): DetailSection[] {
  const owners = topicOwners(t)
  const facts = [
    { label: 'Domain', value: t.area ?? NO_AREA },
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
