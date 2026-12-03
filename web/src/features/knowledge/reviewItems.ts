import { useMemo } from 'react'
import { useRouter } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { checkState, checkText } from '../improvement/check-state'
import { improvementApi } from '../improvement/api'
import type { ProposalSummary } from '../improvement/types'
import { CURATOR_PROPOSALS_KEY } from './curatorReview'
import { autopilotOn, HELD_FOR_PEOPLE } from '../improvement/autopilot'
import { canOpenReview, learnedChecksOn } from './learnedChecks'
import { proposalPath } from '../improvement/paths'
import type { KnowledgeMemoryRow } from './memoryGroups'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { currentBrand } from '../../brand'
import { decisionPath } from '../decisions/types'
import { decideRequestPath } from '../decisions/requests'
import { useKnowledgeData } from './needsYou'
import { topicItemKey } from './TopicItemPanel'
import { topicHref } from './topics'
import { useTopics } from './useTopics'

export type ReviewGroup = 'conflicts' | 'decisions' | 'questions' | 'definitions' | 'learned'

export interface ReviewItem {
  key: string
  group: ReviewGroup
  title: string
  sub: string
  href: string
  action: string
  mark: 'conflict' | 'settled' | 'you' | 'question'
}

export const REVIEW_GROUPS: { id: ReviewGroup; label: string; hint: string }[] = [
  {
    id: 'conflicts',
    label: 'Conflicts and out of date',
    hint: 'Two meanings in use, or a rule a decision replaced',
  },
  {
    id: 'decisions',
    label: 'Decisions waiting',
    hint: 'Recorded in your name. Confirm to make them binding.',
  },
  {
    id: 'questions',
    label: 'Open questions',
    hint: 'Asked in domains you decide for',
  },
  {
    id: 'definitions',
    label: 'Your definitions',
    hint: 'Yours, not reviewed or out of date',
  },
  {
    id: 'learned',
    label: 'Company memory, waiting for approval',
    hint: 'A domain owner has to approve these',
  },
]

export const HELD_GROUP = {
  label: HELD_FOR_PEOPLE,
  get hint() {
    return `${currentBrand().full} decides new knowledge on its own and left these to a person`
  },
}

export function useReviewItems() {
  const context = useRouter().options.context as { api: ApiClient; bootstrap: Bootstrap }
  const { api, bootstrap } = context
  const data = useTopics(api, bootstrap)
  const queues = useKnowledgeData()
  const me = bootstrap.user.id ?? null
  const autopilot = autopilotOn(bootstrap)
  const checks = learnedChecksOn(bootstrap) || autopilot
  const reviewOpens = canOpenReview(bootstrap)
  const role = queues.memory.data?.role ?? 'member'
  const proposals = useQuery({
    queryKey: CURATOR_PROPOSALS_KEY,
    queryFn: () => improvementApi(api).proposals({ status: 'open' }),
    enabled: checks && role !== 'member',
    staleTime: 30_000,
  })
  const items = useMemo<ReviewItem[]>(() => {
    const out: ReviewItem[] = []
    const inConflict = new Set<string>()
    for (const t of data.topics)
      for (const d of t.disagreements) {
        inConflict.add(d.a.id)
        inConflict.add(d.b.id)
        if (!d.canSettle) continue
        out.push({
          key: `d:${d.key}`,
          group: 'conflicts',
          title:
            d.why === 'conflict'
              ? `${t.name}: two meanings in use`
              : `${t.name}: a learned rule is out of date`,
          sub:
            d.why === 'conflict'
              ? `“${d.a.title}” or “${d.b.title}”`
              : `“${d.b.title}” was replaced by “${d.a.title}”`,
          href: topicHref(t.id),
          action: d.why === 'conflict' ? 'Settle' : 'Retire it',
          mark: d.why === 'conflict' ? 'conflict' : 'settled',
        })
      }
    for (const row of queues.pending.data?.items ?? [])
      if (row.status === 'pending' && row.can_confirm)
        out.push({
          key: `p:${row.id}`,
          group: 'decisions',
          title: row.title,
          sub: row.domain_name ?? 'Organization-wide',
          href: decisionPath(row.id),
          action: 'Confirm',
          mark: 'you',
        })
    for (const row of queues.requests.data ?? [])
      if (row.status === 'open' && row.can_decide)
        out.push({
          key: `r:${row.id}`,
          group: 'questions',
          title: row.question,
          sub: `${row.domain_name ?? 'Organization-wide'} · asked by ${row.requested_by_name ?? 'someone'}${row.votes > 1 ? ` and ${row.votes - 1} more` : ''}`,
          href: decideRequestPath(row.id),
          action: 'Answer',
          mark: 'question',
        })
    for (const d of data.definitionRows)
      if (me && d.ownerId === me && (d.review === 'not_reviewed' || d.review === 'out_of_date'))
        out.push({
          key: `f:${d.key}`,
          group: 'definitions',
          title: d.name,
          sub: d.review === 'out_of_date' ? 'Out of date' : 'Not reviewed',
          href:
            d.kind === 'metric'
              ? d.href
              : `/knowledge/definitions?sel=${encodeURIComponent(d.key)}`,
          action: 'Review',
          mark: 'you',
        })
    const counted = checks
      ? learnedProposals(
          proposals.data ?? [],
          data.memoryRows,
          inConflict,
          reviewOpens ? proposalPath : undefined,
          out,
        )
      : new Set<string>()
    for (const m of data.memoryRows)
      if (
        m.needsAction &&
        !inConflict.has(m.item.id) &&
        m.item.state === 'active' &&
        !m.item.dismissed &&
        !(m.item.review_proposal_id && counted.has(m.item.review_proposal_id))
      )
        out.push({
          key: `m:${m.item.id}`,
          group: 'learned',
          title: m.title,
          sub: `${m.area ?? 'No domain yet'} · ${m.statement}`,
          href: `/knowledge/memory?sel=${encodeURIComponent(topicItemKey.memory(m.item.id).replace(/^memory:/, ''))}`,
          action: 'Review',
          mark: 'you',
        })
    return out
  }, [
    data.topics,
    data.definitionRows,
    data.memoryRows,
    queues.pending.data,
    queues.requests.data,
    me,
    checks,
    reviewOpens,
    proposals.data,
  ])
  const pending =
    data.pending ||
    [queues.definitions, queues.memory, queues.pending, queues.requests].some((q) => q.isLoading) ||
    proposals.isLoading
  return { items, pending }
}

const memoryHref = (itemId: string) =>
  `/knowledge/memory?sel=${encodeURIComponent(topicItemKey.memory(itemId).replace(/^memory:/, ''))}`

function learnedProposals(
  proposals: readonly ProposalSummary[],
  memoryRows: readonly KnowledgeMemoryRow[],
  inConflict: ReadonlySet<string>,
  reviewHref: ((proposalId: string) => string) | undefined,
  out: ReviewItem[],
): Set<string> {
  const byItem = new Map(memoryRows.map((m) => [m.item.id, m]))
  const counted = new Set<string>()
  for (const p of proposals) {
    if (!p.can_decide || p.target_kind !== 'memory') continue
    const involved = [...(p.target_id ? [p.target_id] : []), ...(p.conflict_item_ids ?? [])]
    if (involved.some((id) => inConflict.has(id))) continue
    counted.add(p.id)
    const row = p.target_id ? byItem.get(p.target_id) : undefined
    out.push({
      key: `lp:${p.id}`,
      group: 'learned',
      title: row?.title ?? p.title,
      sub: [autopilotOn() ? undefined : checkText(checkState(p)), row?.area, p.statement]
        .filter(Boolean)
        .join(' · '),
      href: row ? memoryHref(row.item.id) : (reviewHref?.(p.id) ?? '/knowledge/memory'),
      action: 'Review',
      mark: 'you',
    })
  }
  return counted
}
