import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  ActivityList,
  AppLink,
  ConfirmAction,
  FactList,
  KpiTiles,
  StateView,
  UrlTabs,
  momentText,
  type Fact,
  type FeedStatus,
} from '../../patterns'
import type { DetailPageProps } from '../../patterns/DetailPage'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import {
  LEARNED_QUERY_KEY,
  brainLearnedApi,
  type Contradiction,
  type EventKind,
  type Learned,
  type LearnedEvent,
} from './api'

export const LEARNED_COPY = {
  title: 'What the Brain learned',
  subtitle: 'What Agnes learned from conversations, what changed and why, over the last 30 days.',
  loading: 'Loading what the Brain learned…',
  gone: 'This page is not available.',
  week: 'Last 7 days',
  contradictions: 'Open contradictions',
  noContradictions: 'Nothing to settle.',
  changes: 'Changes',
  noChanges: 'Nothing changed in the last 30 days.',
  noRefused: 'Agnes refused nothing in the last 30 days.',
  undo: 'Undo',
} as const

const KIND_WORD: Record<EventKind, string> = {
  learned: 'Learned',
  changed: 'Changed',
  removed: 'Removed',
  refused: 'Refused',
  settled: 'Contradiction settled',
}

const KIND_STATUS: Record<EventKind, FeedStatus> = {
  learned: { tone: 'ready', label: KIND_WORD.learned },
  changed: { tone: 'ready', label: KIND_WORD.changed },
  removed: { tone: 'unavailable', label: KIND_WORD.removed },
  refused: { tone: 'unavailable', label: KIND_WORD.refused },
  settled: { tone: 'ready', label: KIND_WORD.settled },
}

const eventId = (event: LearnedEvent) => event.id
const eventMoment = (event: LearnedEvent) => event.at
const eventStatus = (event: LearnedEvent) => KIND_STATUS[event.kind]
const eventTitle = (event: LearnedEvent) => event.fact
const eventTag = (event: LearnedEvent) => KIND_WORD[event.kind]

function PageLink({ page }: { page: { url: string; title: string } }) {
  return (
    <AppLink href={page.url} external>
      {page.title || 'Open the page'}
    </AppLink>
  )
}

function Sources({ event }: { event: LearnedEvent }) {
  return (
    <>
      {event.sources.map((source, index) => (
        <span key={`${source.name ?? ''}-${index}`}>
          {index > 0 ? ', ' : null}
          {source.name ?? 'Someone'}
          {source.conversation_url ? (
            <>
              {' · '}
              <AppLink href={source.conversation_url}>Open the conversation</AppLink>
            </>
          ) : null}
        </span>
      ))}
    </>
  )
}

function eventFacts(event: LearnedEvent): Fact[] {
  const facts: Fact[] = []
  if (event.decided_by) facts.push({ label: 'Decided by', value: event.decided_by })
  if (event.reason)
    facts.push({
      label: event.decided_by === 'Agnes' ? "Agnes's reason" : 'Reason',
      value: event.reason,
    })
  if (event.page) facts.push({ label: 'Brain page', value: <PageLink page={event.page} /> })
  if (event.sources.length) facts.push({ label: 'Came from', value: <Sources event={event} /> })
  return facts
}

function EventPanel({
  event,
  onUndo,
}: {
  event: LearnedEvent
  onUndo: (event: LearnedEvent) => void
}) {
  return (
    <>
      <FactList layout="stacked" label={`About “${event.fact}”`} facts={eventFacts(event)} />
      {event.can_undo ? (
        <Button variant="secondary" onClick={() => onUndo(event)}>
          {LEARNED_COPY.undo}
        </Button>
      ) : null}
    </>
  )
}

function weekTiles(data: Learned) {
  const { week } = data
  return [
    {
      label: 'Learned',
      value: week.learned,
      footnote:
        week.refused === null || week.refused === undefined
          ? undefined
          : `${pluralize(week.refused, 'proposal')} refused`,
    },
    { label: 'Changed', value: week.changed },
    { label: 'Removed', value: week.removed },
    {
      label: 'Contradictions open',
      value: week.contradictions_open,
      footnote: week.settled ? pluralize(week.settled, 'settled', 'settled') : undefined,
    },
  ]
}

function contradictionItems(
  rows: Contradiction[],
  now: Date,
  open: (href: string, external: boolean) => void,
) {
  return rows.map((row) => {
    const href = row.settle_url ?? row.page?.url ?? null
    const base = {
      id: row.id,
      tone: (row.settle_url ? 'needs-you' : 'waiting') as 'needs-you' | 'waiting',
      title: row.question,
      context: row.current ? `In the Brain now: ${row.current}` : undefined,
      when: row.requested_at ? momentText(row.requested_at, now) : undefined,
    }
    return href ? { ...base, onOpen: () => open(href, !row.settle_url) } : base
  })
}

function eventFeed(
  events: LearnedEvent[],
  {
    selected,
    onSelect,
    onUndo,
    empty,
    now,
  }: {
    selected: string | null
    onSelect: (id: string | null) => void
    onUndo: (event: LearnedEvent) => void
    empty: string
    now: Date
  },
) {
  const current = events.find((event) => event.id === selected) ?? null
  return (
    <ActivityList<LearnedEvent>
      layout="feed"
      label={LEARNED_COPY.changes}
      items={events}
      id={eventId}
      moment={eventMoment}
      status={eventStatus}
      title={eventTitle}
      tag={eventTag}
      selectedId={current?.id ?? null}
      selectedPanel={current ? <EventPanel event={current} onUndo={onUndo} /> : undefined}
      onActivate={(event) => onSelect(event.id === selected ? null : event.id)}
      emptyMessage={empty}
      now={now}
      clamp={2}
    />
  )
}

export function useLearnedPage(
  api: ApiClient,
  {
    selected,
    onSelect,
    navigate,
  }: {
    selected: string | null
    onSelect: (id: string | null) => void
    navigate: (href: string) => void
  },
): { page: DetailPageProps<Learned>; dialog: ReactNode } {
  const client = useMemo(() => brainLearnedApi(api), [api])
  const queryClient = useQueryClient()
  const [undoing, setUndoing] = useState<LearnedEvent | null>(null)
  const query = useQuery({
    queryKey: [...LEARNED_QUERY_KEY, 30],
    queryFn: () => client.learned(30),
  })
  const undo = useMutation({
    mutationFn: (event: LearnedEvent) => client.undo(event.item_id ?? ''),
    onSuccess: () => {
      toast.success('Undone. Agnes no longer uses this fact.')
      setUndoing(null)
    },
    onError: (error: Error) => toast.error(humanError(error)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: LEARNED_QUERY_KEY }),
  })

  const open = (href: string, external: boolean) => {
    if (external) window.location.assign(href)
    else navigate(href)
  }

  const dialog = (
    <ConfirmAction
      open={undoing !== null}
      title={`Undo “${undoing?.fact ?? ''}”?`}
      body="Agnes stops using this fact for everyone and it leaves the Brain pages. Its history stays in the Brain's records."
      confirmLabel={LEARNED_COPY.undo}
      busyLabel="Undoing…"
      busy={undo.isPending}
      tone="danger"
      onCancel={() => setUndoing(null)}
      onConfirm={() => undoing && undo.mutate(undoing)}
    />
  )

  const page: DetailPageProps<Learned> = {
    query,
    wide: true,
    loading: LEARNED_COPY.loading,
    notFound: <StateView state="empty" size="page" titleAs="h1" title={LEARNED_COPY.gone} />,
    header: () => ({ title: LEARNED_COPY.title, subtitle: LEARNED_COPY.subtitle }),
    sections: (data) => {
      const now = new Date()
      const feedProps = { selected, onSelect, onUndo: setUndoing, now }
      const changes = eventFeed(
        data.events.filter((event) => event.kind !== 'refused'),
        { ...feedProps, empty: LEARNED_COPY.noChanges },
      )
      return [
        {
          id: 'week',
          title: LEARNED_COPY.week,
          body: <KpiTiles label={LEARNED_COPY.week} tiles={weekTiles(data)} columns={4} />,
        },
        {
          id: 'contradictions',
          title: LEARNED_COPY.contradictions,
          body: data.contradictions.length ? (
            <ActivityList
              label={LEARNED_COPY.contradictions}
              items={contradictionItems(data.contradictions, now, open)}
            />
          ) : (
            <StateView state="empty" message={LEARNED_COPY.noContradictions} />
          ),
        },
        {
          id: 'changes',
          title: LEARNED_COPY.changes,
          body: data.sees_refused ? (
            <UrlTabs
              label="Which changes"
              source={{ param: 'view' }}
              defaultTab="changes"
              resetParams={['event']}
              tabs={[
                { id: 'changes', title: 'All changes', content: changes },
                {
                  id: 'refused',
                  title: 'What Agnes refused',
                  content: eventFeed(
                    data.events.filter((event) => event.kind === 'refused'),
                    { ...feedProps, empty: LEARNED_COPY.noRefused },
                  ),
                },
              ]}
            />
          ) : (
            changes
          ),
        },
      ]
    },
  }
  return { page, dialog }
}
