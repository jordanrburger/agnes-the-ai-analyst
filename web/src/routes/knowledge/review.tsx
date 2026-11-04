import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { IndexPage, ListRow, StateView } from '../../patterns'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import {
  REVIEW_GROUPS,
  useReviewItems,
  type ReviewGroup,
  type ReviewItem,
} from '../../features/knowledge/reviewItems'
import { knowledgeHeader } from '../../features/knowledge/tabs'
import '../../features/knowledge/KnowledgeHome.css'

export const Route = createFileRoute('/knowledge/review')({
  component: ReviewRoute,
})

const GLYPH: Record<ReviewItem['mark'], string> = {
  conflict: '≠',
  settled: '↺',
  you: '!',
  question: '?',
}

function ReviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { items, pending } = useReviewItems()
  const [group, setGroup] = useState<ReviewGroup | 'all'>('all')

  const count = (g: ReviewGroup) => items.filter((i) => i.group === g).length
  const shown = REVIEW_GROUPS.filter((g) => (group === 'all' || group === g.id) && count(g.id) > 0)

  return (
    <IndexPage
      header={knowledgeHeader('review')}
      nav={knowledgeNav(api, bootstrap)}
      sections={
        pending ? (
          <StateView state="loading" message="Gathering what needs you" />
        ) : items.length === 0 ? (
          <StateView state="empty" message="Nothing is waiting on you." />
        ) : (
          <div className="kreview">
            <div className="kreview__chips" role="group" aria-label="Show">
              {[
                { id: 'all' as const, label: 'All', n: items.length },
                ...REVIEW_GROUPS.map((g) => ({ id: g.id, label: g.label, n: count(g.id) })),
              ].map((c) =>
                c.n === 0 && c.id !== 'all' ? null : (
                  <button
                    key={c.id}
                    type="button"
                    className="kreview__chip"
                    aria-pressed={group === c.id}
                    onClick={() => setGroup(c.id)}
                  >
                    {c.label} <span className="knowledge-coverage__n">{c.n}</span>
                  </button>
                ),
              )}
            </div>
            {shown.map((g) => (
              <section key={g.id} className="kreview__group" aria-labelledby={`kreview-${g.id}`}>
                <div className="kreview__head">
                  <h2 id={`kreview-${g.id}`}>{g.label}</h2>
                  <span>{g.hint}</span>
                </div>
                <div className="kreview__list">
                  {items
                    .filter((i) => i.group === g.id)
                    .map((i) => (
                      <ListRow
                        key={i.key}
                        size="large"
                        href={i.href}
                        mark={
                          <span
                            className="knowledge-issue__mark"
                            data-why={i.mark}
                            aria-hidden="true"
                          >
                            {GLYPH[i.mark]}
                          </span>
                        }
                        title={i.title}
                        sub={i.sub}
                        clamp={1}
                        trailing={
                          <span className="knowledge-issue__who" data-you="">
                            {i.action}
                          </span>
                        }
                      />
                    ))}
                </div>
              </section>
            ))}
          </div>
        )
      }
    />
  )
}
