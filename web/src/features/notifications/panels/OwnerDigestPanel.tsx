import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { MouseEvent } from 'react'
import { unwrap } from '../../../api/errors'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import { KindTile, ListRow, OutcomeView, StateView, pluralize, shortDate } from '../../../patterns'
import type { NotificationItem } from '../api'

type DigestItem = components['schemas']['OwnerDigestItemOut']

export interface OwnerDigestPanelProps {
  api: ApiClient
  item: NotificationItem
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
}

function sub(entry: DigestItem, now: Date): string {
  const parts = [pluralize(entry.people, 'person asked', 'people asked')]
  if (entry.since) parts.push(`since ${shortDate(new Date(entry.since), now)}`)
  if (entry.passed_on) parts.unshift('Passed to the Decision Owners')
  return parts.join(' · ')
}

export function OwnerDigestPanel({ api, item, now, onOpenPage }: OwnerDigestPanelProps) {
  const digest = useQuery({
    queryKey: ['owner-digest'],
    queryFn: () => unwrap(api.GET('/api/memory/owner-digest')),
  })
  if (digest.isPending) return <StateView state="loading" message="Loading what waits on you" />
  if (digest.isError)
    return (
      <StateView
        state="failed"
        message="What waits on you could not be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void digest.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const items = digest.data.items
  return (
    <OutcomeView
      mark={<KindTile kind="memory" size={44} />}
      title={
        items.length
          ? pluralize(items.length, 'item waits on you', 'items wait on you')
          : 'Nothing waits on you now'
      }
      description={
        items.length
          ? 'Open each one to decide it. Items passed to the Decision Owners come first.'
          : 'Everything in this digest has been settled since it was sent.'
      }
    >
      {items.map((entry) => (
        <ListRow
          key={`${entry.kind}:${entry.item_id}`}
          href={entry.url}
          title={entry.title}
          sub={sub(entry, now)}
          onClick={(event: MouseEvent<HTMLAnchorElement>) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            event.preventDefault()
            onOpenPage(item, entry.url)
          }}
        />
      ))}
    </OutcomeView>
  )
}
