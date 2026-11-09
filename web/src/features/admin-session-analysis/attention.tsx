import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { AppLink, ListRow, StateView, relativeAgo, type DetailSection } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { FINDING_KIND_LABELS, findingSummary, subjectName } from '../improvement/finding-columns'
import {
  FINDINGS_PATH,
  IMPROVEMENT_PATH,
  QUESTIONS_PATH,
  proposalPath,
  type ReviewRoles,
} from '../improvement/paths'
import type { TopicFinding } from '../improvement/types'
import { UNPLACED, type SessionAnalysisApi, type Status, type Summary } from './api'
import { failureLabel, fmtN, pct, rateText, sentimentLabel } from './format'
import { hrefFor, type Resolved, type SaSearch } from './search'

export const ATTENTION_ROWS = 5
const FINDING_ROWS = 3
const MIN_CONVERSATIONS = 20
const GAP_POINTS = 15
const MIN_COUNT = 10
const MIN_SHARE = 20
const PAGE_WINDOWS = [7, 30, 90] as const
const DAY_MS = 86_400_000

const KIND_ORDER: TopicFinding['kind'][] = [
  'low_success',
  'recurring_missing_knowledge',
  'repeated_teaching',
  'agent_low_success',
]

export function useAttentionFindings(client: SessionAnalysisApi, enabled: boolean) {
  return useQuery({
    queryKey: ['admin-session-analysis', 'attention-findings'],
    queryFn: () => client.liveFindings(),
    enabled,
    retry: false,
  })
}

export interface AttentionContext {
  summary: Summary
  status: Status | undefined
  findings: TopicFinding[] | undefined
  findingsOn: boolean
  roles: ReviewRoles
  hierarchy: boolean
  search: SaSearch
  resolved: Resolved
}

interface Row {
  key: string
  title: string
  sub: string
  href: string
  action?: ReactNode
}

function conversations(search: SaSearch, filter: SaSearch): string {
  return hrefFor({ view: 'conversations', days: search.days, corpus: search.corpus, ...filter })
}

function windowDays(finding: TopicFinding): number {
  return Math.round((Date.parse(finding.detected_at) - Date.parse(finding.window_start)) / DAY_MS)
}

function pageWindow(days: number): (typeof PAGE_WINDOWS)[number] {
  return PAGE_WINDOWS.find((option) => option >= days) ?? 90
}

function byUrgency(a: TopicFinding, b: TopicFinding): number {
  return (
    KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind) ||
    Date.parse(b.detected_at) - Date.parse(a.detected_at)
  )
}

function findingLinks(finding: TopicFinding, ctx: AttentionContext): ReactNode {
  const links: ReactNode[] = []
  const node = finding.node_id
  if (node && (finding.level === 'category' || ctx.hierarchy)) {
    const days = pageWindow(windowDays(finding))
    links.push(
      <AppLink
        key="conversations"
        href={hrefFor({
          view: 'conversations',
          days: days === 30 ? undefined : days,
          [finding.level]: node,
        })}
        title={`The last ${days} days, which covers the ${windowDays(finding)} days the finding was judged on`}
      >
        Read conversations
      </AppLink>,
    )
  }
  if (finding.proposal_id)
    links.push(
      <AppLink key="proposal" href={proposalPath(finding.proposal_id)}>
        Skill proposal
      </AppLink>,
    )
  if (finding.kind === 'recurring_missing_knowledge' && ctx.roles.questions)
    links.push(
      <AppLink key="questions" href={QUESTIONS_PATH}>
        Open questions
      </AppLink>,
    )
  if (finding.kind === 'repeated_teaching' && ctx.roles.curator)
    links.push(
      <AppLink key="proposals" href={IMPROVEMENT_PATH}>
        Memory proposals
      </AppLink>,
    )
  if (links.length === 0) return undefined
  return <span className="tw:flex tw:flex-wrap tw:gap-3">{links}</span>
}

function findingRow(finding: TopicFinding, ctx: AttentionContext): Row {
  const panel = finding.node_id && ctx.hierarchy
  return {
    key: `finding-${finding.id}`,
    title: `${FINDING_KIND_LABELS[finding.kind]}: ${subjectName(finding)}`,
    sub: `${findingSummary(finding)} · found ${relativeAgo(finding.detected_at)}`,
    href: panel ? hrefFor({ ...ctx.search, node: finding.node_id! }) : FINDINGS_PATH,
    action: findingLinks(finding, ctx),
  }
}

function lowestCategory(ctx: AttentionContext, shown: TopicFinding[]): Row | null {
  const { summary } = ctx
  const total = summary.by_category.reduce((sum, row) => sum + row.total, 0)
  if (!summary.taxonomy.available || !total) return null
  const succeeded = summary.by_category.reduce((sum, row) => sum + row.succeeded, 0)
  const overall = pct(succeeded, total)
  const covered = new Set(
    narrowed(ctx) ? [] : shown.filter((f) => f.kind === 'low_success').map((f) => f.node_id),
  )
  const worst = summary.by_category
    .filter(
      (row) =>
        row.category_id &&
        row.category_id !== UNPLACED &&
        row.total >= MIN_CONVERSATIONS &&
        !covered.has(row.category_id) &&
        overall - pct(row.succeeded, row.total) >= GAP_POINTS,
    )
    .sort((a, b) => a.succeeded / a.total - b.succeeded / b.total)[0]
  if (!worst?.category_id) return null
  return {
    key: `category-${worst.category_id}`,
    title: `Low success: ${worst.category_name ?? 'Unnamed category'}`,
    sub: `${rateText(worst.succeeded, worst.total)} succeeded, against ${overall}% across the window`,
    href: conversations(ctx.search, { category: worst.category_id, outcome: 'failed' }),
  }
}

function topFailure(ctx: AttentionContext): Row | null {
  const placed = ctx.summary.by_category.reduce((sum, row) => sum + row.total - row.succeeded, 0)
  const typed = ctx.summary.by_failure_type.reduce((sum, row) => sum + row.total, 0)
  const failures = Math.max(placed, typed)
  const top = ctx.summary.by_failure_type
    .filter((row) => row.failure_type)
    .sort((a, b) => b.total - a.total)[0]
  if (!top?.failure_type || top.total < MIN_COUNT || pct(top.total, failures) < MIN_SHARE)
    return null
  return {
    key: `failure-${top.failure_type}`,
    title: `Most failures: ${failureLabel(top.failure_type)}`,
    sub: `${fmtN(top.total)} of ${pluralize(failures, 'failed conversation', 'failed conversations')}`,
    href: conversations(ctx.search, { failure: top.failure_type }),
  }
}

function unhappy(ctx: AttentionContext): Row | null {
  const rows = ctx.summary.by_sentiment
  const total = rows.reduce((sum, row) => sum + row.total, 0)
  const bad = rows.filter(
    (row) => row.user_sentiment === 'frustrated' || row.user_sentiment === 'negative',
  )
  const count = bad.reduce((sum, row) => sum + row.total, 0)
  if (count < MIN_COUNT || pct(count, total) < MIN_SHARE) return null
  const largest = bad.sort((a, b) => b.total - a.total)[0]!
  return {
    key: 'sentiment',
    title: 'People were frustrated or unhappy',
    sub: `${fmtN(count)} of ${pluralize(total, 'multi-turn conversation', 'multi-turn conversations')}`,
    href: conversations(ctx.search, { sentiment: largest.user_sentiment ?? undefined }),
    action: (
      <span className="tw:flex tw:gap-3">
        {bad.map((row) => (
          <AppLink
            key={row.user_sentiment}
            href={conversations(ctx.search, { sentiment: row.user_sentiment ?? undefined })}
          >
            {`${sentimentLabel(row.user_sentiment)} (${fmtN(row.total)})`}
          </AppLink>
        ))}
      </span>
    ),
  }
}

function backlog(ctx: AttentionContext): Row | null {
  const status = ctx.status
  if (!status?.waiting_count || !status.oldest_waiting_at || !status.interval_minutes) return null
  const age = Date.now() - Date.parse(status.oldest_waiting_at)
  if (age < 2 * status.interval_minutes * 60_000) return null
  return {
    key: 'backlog',
    title: `${pluralize(status.waiting_count, 'session', 'sessions')} waiting to be analyzed`,
    sub: `The oldest has waited since ${relativeAgo(status.oldest_waiting_at)}, more than two runs.`,
    href: '/admin/server-config#session_analysis',
  }
}

export function attentionRows(ctx: AttentionContext): { rows: Row[]; moreFindings: number } {
  const live = (ctx.findings ?? []).slice().sort(byUrgency)
  const picked = live.slice(0, FINDING_ROWS)
  const shown = picked.map((finding) => findingRow(finding, ctx))
  const computed = [
    lowestCategory(ctx, picked),
    topFailure(ctx),
    unhappy(ctx),
    backlog(ctx),
  ].filter((row): row is Row => row !== null)
  return {
    rows: [...shown, ...computed].slice(0, ATTENTION_ROWS),
    moreFindings: Math.max(0, live.length - shown.length),
  }
}

function findingsDays(ctx: AttentionContext): number {
  return Math.max(0, ...(ctx.findings ?? []).map(windowDays))
}

function narrowed(ctx: AttentionContext): boolean {
  return (
    ctx.resolved.corpus !== 'all' ||
    (ctx.findings ?? []).some((finding) => windowDays(finding) !== ctx.resolved.days)
  )
}

export function attentionSection(ctx: AttentionContext): DetailSection {
  const { rows, moreFindings } = attentionRows(ctx)
  const total = (ctx.findings ?? []).length
  return {
    id: 'attention',
    title: 'Needs attention',
    actions:
      ctx.findingsOn && total > 0 ? (
        <AppLink href={FINDINGS_PATH}>
          {moreFindings ? `All ${pluralize(total, 'finding', 'findings')}` : 'Findings'}
        </AppLink>
      ) : undefined,
    footer:
      ctx.findings?.length && narrowed(ctx)
        ? `Findings come from a daily check over the last ${findingsDays(ctx)} days across chat and analyst, so they don't follow the window or source chosen above. The other rows do.`
        : undefined,
    body:
      rows.length === 0 ? (
        <StateView state="empty" message="Nothing needs attention in this window." />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {rows.map((row) => (
            <ListRow
              key={row.key}
              href={row.href}
              title={row.title}
              sub={row.sub}
              action={row.action}
            />
          ))}
        </div>
      ),
  }
}
