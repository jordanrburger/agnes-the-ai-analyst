import { useQuery } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useMemo, type MouseEvent } from 'react'
import type { ApiClient } from '../../../api/client'
import { loadPage } from '../../../pageData'
import { KindTile, ListRow, OutcomeView, StateView } from '../../../patterns'
import { improvementApi } from '../../improvement/api'
import { checkState } from '../../improvement/check-state'
import { IMPROVEMENT_PATH, proposalPath, reviewRoles } from '../../improvement/paths'
import { proposalTitle } from '../../improvement/proposal-columns'
import { reviewQueueSummary } from '../../improvement/proposalList'
import type { NotificationItem } from '../api'
import { PageLink } from '../PageLink'
import { pluralize } from '../../../patterns/pluralize'

export interface ReviewQueuePanelProps {
  api: ApiClient
  item: NotificationItem
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const SHOWN = 5

export function ReviewQueuePanel({ api, item, onOpenPage, onMarkRead }: ReviewQueuePanelProps) {
  const { bootstrap } = useRouteContext({ from: '__root__' })
  const client = useMemo(() => improvementApi(api), [api])
  const queue = useQuery({
    queryKey: ['improvement', 'proposals', 'inbox-summary'],
    queryFn: async () => {
      const page = bootstrap.memory_review ? {} : await loadPage(api, 'memory_review')
      const withRoles = { ...bootstrap, ...page }
      if (!withRoles.memory_review) throw new Error('review_roles_unavailable')
      return reviewQueueSummary(client, reviewRoles(withRoles), SHOWN)
    },
  })
  if (queue.isPending) return <StateView state="loading" message="Loading the review queue" />
  if (queue.isError)
    return (
      <StateView
        state="failed"
        message="The review queue could not be loaded. Open Review to see it."
      />
    )
  const { total, rows } = queue.data
  return (
    <OutcomeView
      mark={<KindTile kind="memory" size={44} />}
      title={pluralize(total, 'proposal waits for review', 'proposals wait for review')}
      description={total > rows.length ? `The ${rows.length} newest are below.` : undefined}
      actions={
        <PageLink
          item={item}
          href={IMPROVEMENT_PATH}
          primary
          onOpenPage={onOpenPage}
          onMarkRead={onMarkRead}
        >
          Open Review
        </PageLink>
      }
    >
      {rows.map((row) => (
        <ListRow
          key={row.id}
          href={proposalPath(row.id)}
          title={proposalTitle(row)}
          sub={checkState(row).label}
          onClick={(event: MouseEvent<HTMLAnchorElement>) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            event.preventDefault()
            onOpenPage(item, proposalPath(row.id))
          }}
        />
      ))}
    </OutcomeView>
  )
}
