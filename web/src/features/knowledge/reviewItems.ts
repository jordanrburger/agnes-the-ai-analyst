import { useMemo } from 'react'
import { useRouter } from '@tanstack/react-router'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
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
    hint: 'Two meanings in use, or a learned rule a decision replaced',
  },
  {
    id: 'decisions',
    label: 'Decisions waiting',
    hint: 'Recorded in your name, waiting for you to confirm',
  },
  {
    id: 'questions',
    label: 'Open questions',
    hint: 'Asked and not answered yet, in subjects you decide for',
  },
  {
    id: 'definitions',
    label: 'Your definitions',
    hint: 'Definitions you own that nobody has reviewed, or that went out of date',
  },
  {
    id: 'learned',
    label: 'Learned, waiting for approval',
    hint: 'Things Agnes picked up that a curator has to approve',
  },
]

export function useReviewItems() {
  const context = useRouter().options.context as { api: ApiClient; bootstrap: Bootstrap }
  const { api, bootstrap } = context
  const data = useTopics(api, bootstrap, true)
  const queues = useKnowledgeData()
  const me = bootstrap.user.id ?? null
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
          sub: `${row.domain_name ?? 'Organization-wide'} · recorded by ${row.recorded_by ?? 'someone'} in your name`,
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
          sub:
            d.review === 'out_of_date'
              ? 'Out of date · check it still holds'
              : 'Not reviewed · agree it or fix it',
          href: `/knowledge/definitions?sel=${encodeURIComponent(d.key)}`,
          action: 'Review',
          mark: 'you',
        })
    for (const m of data.memoryRows)
      if (
        m.needsAction &&
        !inConflict.has(m.item.id) &&
        m.item.state === 'active' &&
        !m.item.dismissed
      )
        out.push({
          key: `m:${m.item.id}`,
          group: 'learned',
          title: m.title,
          sub: `${m.area ?? 'No subject yet'} · ${m.statement}`,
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
  ])
  const pending =
    data.pending ||
    [queues.definitions, queues.memory, queues.pending, queues.requests].some((q) => q.isLoading)
  return { items, pending }
}
