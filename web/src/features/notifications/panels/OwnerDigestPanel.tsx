import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useState, type MouseEvent } from 'react'
import { unwrap } from '../../../api/errors'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import {
  ConfirmAction,
  KindTile,
  ListRow,
  OutcomeView,
  PanelFilter,
  QUICK_FILTER_THRESHOLD,
  StateView,
  Timestamp,
  matchesAllTerms,
  pluralize,
} from '../../../patterns'
import type { NotificationItem } from '../api'
import { MAX_FIND } from '../inboxSearch'
import { QuestionAskPanel } from './QuestionAskPanel'

type DigestItem = components['schemas']['OwnerDigestItemOut']

export interface OwnerDigestPanelProps {
  api: ApiClient
  item: NotificationItem
  now: Date
  query?: string
  onOpenPage: (item: NotificationItem, href: string) => void
}

function sub(entry: DigestItem): string {
  const parts = [pluralize(entry.people, 'person asked', 'people asked')]
  if (entry.passed_on) parts.unshift('Passed to the Decision Owners')
  return parts.join(' · ')
}

export function OwnerDigestPanel({
  api,
  item,
  now,
  query = '',
  onOpenPage,
}: OwnerDigestPanelProps) {
  const [askId, setAskId] = useState<string | null>(null)
  const [draft, setDraft] = useState(false)
  const [confirmBack, setConfirmBack] = useState(false)
  const navigate = useNavigate()
  const setQuery = (find: string) =>
    void navigate({
      to: '.',
      search: (prev: Record<string, unknown>) => ({
        ...prev,
        find: find.slice(0, MAX_FIND) || undefined,
      }),
      replace: true,
    })
  const digest = useQuery({
    queryKey: ['owner-digest'],
    queryFn: () => unwrap(api.GET('/api/memory/owner-digest')),
  })
  const back = () => {
    setConfirmBack(false)
    setDraft(false)
    setAskId(null)
    void digest.refetch()
  }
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
  if (askId)
    return (
      <>
        <Button
          variant="invisible"
          size="small"
          onClick={() => (draft ? setConfirmBack(true) : back())}
        >
          Back to what waits on you
        </Button>
        <ConfirmAction
          open={confirmBack}
          title="Discard your answer?"
          body="Your answer to this question has not been sent. Going back discards it."
          confirmLabel="Discard answer"
          busy={false}
          onCancel={() => setConfirmBack(false)}
          onConfirm={back}
        />
        <QuestionAskPanel
          key={askId}
          api={api}
          item={item}
          askId={askId}
          now={now}
          onDirtyChange={setDraft}
        />
      </>
    )
  const items = digest.data.data
  const shown = query.trim()
    ? items.filter((entry) => matchesAllTerms([entry.title, entry.reason ?? ''], query))
    : items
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
      {items.length > QUICK_FILTER_THRESHOLD && (
        <PanelFilter search={{ label: 'Find an item', value: query, onChange: setQuery }} />
      )}
      {shown.length === 0 && items.length > 0 && (
        <StateView
          state="nothing_found"
          message="Nothing matches that search."
          action={
            <Button size="small" variant="secondary" onClick={() => setQuery('')}>
              Clear search
            </Button>
          }
        />
      )}
      {shown.map((entry) => (
        <ListRow
          key={`${entry.kind}:${entry.item_id}`}
          href={entry.url}
          title={entry.title}
          sub={sub(entry)}
          meta={entry.since ? <Timestamp value={entry.since} now={now} /> : undefined}
          onClick={(event: MouseEvent<HTMLAnchorElement>) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            event.preventDefault()
            if (entry.kind === 'question') setAskId(entry.item_id)
            else onOpenPage(item, entry.url)
          }}
        />
      ))}
    </OutcomeView>
  )
}
