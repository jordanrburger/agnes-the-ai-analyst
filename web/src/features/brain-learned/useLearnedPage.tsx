import { Button } from '@keboola/design'
import { BookCheck, CheckCheck, FileText, Users } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  ActivityList,
  AppLink,
  Chart,
  ConfirmAction,
  FactList,
  MetricCard,
  MetricCardGrid,
  Pager,
  UrlTabs,
  momentText,
  shortDate,
  type Fact,
  type FeedStatus,
} from '../../patterns'
import { LandingCard, LandingCardGrid, LandingSection } from '../../patterns/LandingPage'
import { calendarDay } from '../../patterns/moment'
import { pluralize } from '../../patterns/pluralize'
import { SectionEmpty } from '../../patterns/SectionEmpty'
import { toast } from '../../patterns/toast'
import {
  LEARNED_QUERY_KEY,
  brainLearnedApi,
  type EventKind,
  type Learned,
  type LearnedEvent,
} from './api'
import { delta, hotMeta, storyFollow, storyLine } from './story'

type Hot = Learned['hot'][number]

export const LEARNED_COPY = {
  title: 'What the Brain learned',
  eyebrow: 'This week in the Brain',
  week: 'This week',
  hot: 'What people are trying to settle',
  noHot: 'Nothing waits for a decision',
  noHotBody:
    'When a new statement disagrees with what the Brain says, or many people keep asking something it cannot answer, it shows up here first.',
  settled: 'Settled this week',
  noSettled: 'Nothing settled yet',
  noSettledBody: 'Decisions made here show up so people know they can ask about them.',
  grew: 'Where the Brain grew',
  taught: 'Who taught it',
  changes: 'Every change',
  noChanges: 'Nothing changed in the last 30 days.',
  noRefused: 'Agnes refused nothing in the last 30 days.',
  undo: 'Undo',
} as const

export const PAGE_SIZE = 25

export const DEFINITIONS = {
  learned:
    'New facts the Brain stored this week, from what people taught or corrected in their conversations.',
  corrected:
    'Facts the Brain already had whose statement changed this week, because someone said otherwise.',
  waiting:
    'Things only a person can settle: a new statement that disagrees with what the Brain says, and, for admins, questions people keep asking that the Brain cannot answer.',
  settled:
    'Contradictions and open questions someone decided this week. The Brain now gives the decided answer.',
} as const

const KIND_WORD: Record<EventKind, string> = {
  learned: 'Learned',
  changed: 'Corrected',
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
const eventTag = (event: LearnedEvent) => {
  const who = event.sources.find((s) => s.name)?.name
  return who ? `${KIND_WORD[event.kind]} · from ${who}` : KIND_WORD[event.kind]
}

const isInApp = (href: string) => href.startsWith('/')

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
  if (event.before) facts.push({ label: 'It used to say', value: event.before })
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

function eventFeed(
  events: LearnedEvent[],
  {
    selected,
    onSelect,
    onUndo,
    empty,
    now,
    page,
  }: {
    selected: string | null
    onSelect: (id: string | null) => void
    onUndo: (event: LearnedEvent) => void
    empty: string
    now: Date
    page: number
  },
) {
  const last = Math.max(1, Math.ceil(events.length / PAGE_SIZE))
  const shownPage = Math.min(Math.max(page, 1), last)
  const shown = events.slice((shownPage - 1) * PAGE_SIZE, shownPage * PAGE_SIZE)
  const current = shown.find((event) => event.id === selected) ?? null
  return (
    <>
      <ActivityList<LearnedEvent>
        layout="feed"
        label={LEARNED_COPY.changes}
        items={shown}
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
      <Pager
        label="Pages of changes"
        page={shownPage}
        range={{ total: events.length, pageSize: PAGE_SIZE, noun: 'changes' }}
      />
    </>
  )
}

function hotFacts(hot: Hot, now: Date): Fact[] {
  const currentBy = hot.current_by ?? []
  const newerBy = hot.newer_by ?? []
  if (hot.kind === 'contradiction')
    return [
      {
        label: currentBy.length
          ? `In the Brain now, from ${currentBy.join(' and ')}`
          : 'In the Brain now',
        value: hot.current ?? '',
      },
      {
        label: newerBy.length ? `New, from ${newerBy.join(' and ')}` : 'New statement',
        value: hot.newer ?? '',
      },
      { label: 'Why it matters', value: hotMeta(hot) || 'Raised this week' },
    ]
  return [
    { label: 'Asked by', value: hotMeta(hot) || 'One person' },
    ...(hot.last_seen ? [{ label: 'Last asked', value: momentText(hot.last_seen, now) }] : []),
    { label: 'Who decides', value: hot.who_decides ? `${hot.who_decides} owners` : 'An admin' },
  ]
}

function HotLead({ hot, now, open }: { hot: Hot; now: Date; open: (href: string) => void }) {
  return (
    <LandingCard
      title={hot.title}
      link={hot.page ? { label: 'Open in the Brain', href: hot.page.url } : undefined}
    >
      <FactList layout="stacked" label={hot.title} facts={hotFacts(hot, now)} />
      {hot.href ? (
        <Button variant="primary" onClick={() => open(hot.href!)}>
          {hot.kind === 'contradiction' ? 'Settle it' : 'Answer it'}
        </Button>
      ) : null}
    </LandingCard>
  )
}

function hotRows(rest: Hot[], now: Date, open: (href: string) => void) {
  return rest.map((hot) => {
    const base = {
      id: hot.id,
      tone: 'needs-you' as const,
      title: hot.title,
      context: hotMeta(hot) || undefined,
      when: hot.last_seen ? momentText(hot.last_seen, now) : undefined,
    }
    return hot.href ? { ...base, onOpen: () => open(hot.href!) } : base
  })
}

function weekCards(data: Learned) {
  const { week, last_week: before, daily } = data
  const waiting = (week.questions_open ?? 0) + week.contradictions_open
  return (
    <MetricCardGrid label={LEARNED_COPY.week} columns={4}>
      <MetricCard
        label="Learned"
        info={DEFINITIONS.learned}
        value={week.learned}
        delta={delta(week.learned, before.learned)}
        spark={daily.map((d) => d.learned)}
      />
      <MetricCard
        label="Corrected"
        info={DEFINITIONS.corrected}
        value={week.changed}
        delta={delta(week.changed, before.changed)}
        spark={daily.map((d) => d.changed)}
      />
      <MetricCard
        label="Waiting for a decision"
        info={DEFINITIONS.waiting}
        value={waiting}
        foot={
          week.contradictions_open
            ? pluralize(week.contradictions_open, 'contradiction')
            : undefined
        }
      />
      <MetricCard label="Settled" info={DEFINITIONS.settled} value={data.settled.length} />
    </MetricCardGrid>
  )
}

export function learnedLead(data: Learned): string {
  const follow = storyFollow(data)
  return follow ? `${storyLine(data)} ${follow}` : storyLine(data)
}

function dayLabel(day: string): string {
  const at = calendarDay(day)
  return at ? shortDate(at) : day
}

export function learnedChart(data: Learned): ReactNode {
  return (
    <Chart
      kind="bar"
      label="Facts learned and corrected per day over the last two weeks"
      data={data.daily.map((d) => ({ ...d, day: dayLabel(d.day) }))}
      xKey="day"
      series={[
        { dataKey: 'learned', name: 'Learned' },
        { dataKey: 'changed', name: 'Corrected' },
      ]}
      stacked
      height={140}
      empty="Nothing learned in the last two weeks."
    />
  )
}

export function useLearnedPage(
  api: ApiClient,
  {
    selected,
    page,
    onSelect,
    navigate,
  }: {
    selected: string | null
    page: number
    onSelect: (id: string | null) => void
    navigate: (href: string) => void
  },
) {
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

  const open = (href: string) => {
    if (isInApp(href)) navigate(href)
    else window.location.assign(href)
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

  const blocks = (data: Learned): ReactNode => {
    const now = new Date()
    const feedProps = { selected, onSelect, onUndo: setUndoing, now, page }
    const changes = eventFeed(
      data.events.filter((event) => event.kind !== 'refused'),
      { ...feedProps, empty: LEARNED_COPY.noChanges },
    )
    const [lead, ...rest] = data.hot
    const waiting = (data.week.questions_open ?? 0) + data.week.contradictions_open
    return (
      <>
        {weekCards(data)}
        <LandingSection id="settle" title={LEARNED_COPY.hot} count={waiting}>
          {lead ? (
            <HotLead hot={lead} now={now} open={open} />
          ) : (
            <SectionEmpty icon={<CheckCheck />} title={LEARNED_COPY.noHot}>
              {LEARNED_COPY.noHotBody}
            </SectionEmpty>
          )}
          {rest.length ? (
            <ActivityList label={LEARNED_COPY.hot} items={hotRows(rest, now, open)} />
          ) : null}
        </LandingSection>
        <LandingCardGrid>
          <LandingCard title={LEARNED_COPY.settled} count={data.settled.length || undefined}>
            {data.settled.length ? (
              <ActivityList
                label={LEARNED_COPY.settled}
                items={data.settled.map((row) => ({
                  id: row.id,
                  tone: 'ready' as const,
                  title: row.title,
                  context: [
                    row.answer && row.answer !== row.title ? row.answer : null,
                    row.decided_by,
                  ]
                    .filter(Boolean)
                    .join(' · '),
                  when: momentText(row.at, now),
                }))}
              />
            ) : (
              <SectionEmpty icon={<BookCheck />} title={LEARNED_COPY.noSettled}>
                {LEARNED_COPY.noSettledBody}
              </SectionEmpty>
            )}
          </LandingCard>
          <LandingCard title={LEARNED_COPY.grew} count={data.pages.length || undefined}>
            {data.pages.length ? (
              <ActivityList
                label={LEARNED_COPY.grew}
                items={data.pages.map((page) => ({
                  id: page.url,
                  tone: 'ready' as const,
                  title: page.title,
                  context: `${pluralize(page.facts, 'new fact')} this week`,
                  onOpen: () => open(page.url),
                }))}
              />
            ) : (
              <SectionEmpty icon={<FileText />} title="No page grew yet">
                Brain pages that gain facts this week show up here.
              </SectionEmpty>
            )}
          </LandingCard>
          <LandingCard title={LEARNED_COPY.taught} count={data.week.people || undefined}>
            {data.teachers.length ? (
              <ActivityList
                label={LEARNED_COPY.taught}
                layout="compact"
                items={data.teachers.map((teacher) => ({
                  id: teacher.name,
                  tone: 'ready' as const,
                  title: teacher.name,
                  context: `taught ${pluralize(teacher.facts, 'fact')}`,
                }))}
              />
            ) : (
              <SectionEmpty icon={<Users />} title="Nobody taught it yet">
                People whose conversations teach the Brain show up here.
              </SectionEmpty>
            )}
          </LandingCard>
        </LandingCardGrid>
        <LandingSection title={LEARNED_COPY.changes}>
          {data.sees_refused ? (
            <UrlTabs
              label="Which changes"
              source={{ param: 'view' }}
              defaultTab="changes"
              resetParams={['event', 'page']}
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
          )}
        </LandingSection>
      </>
    )
  }

  return { query, blocks, dialog }
}
