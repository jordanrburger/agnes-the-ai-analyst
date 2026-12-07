import { Button, ButtonInline } from '@keboola/design'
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
  type ActivityItem,
  type Fact,
  type FeedStatus,
  activityText,
} from '../../patterns'
import { LandingCard, LandingCardGrid, LandingSection } from '../../patterns/LandingPage'
import { calendarDay } from '../../patterns/moment'
import { QUESTIONS_PATH, SOURCE_GAPS_PATH } from '../improvement/paths'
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
import { CUT_NOTE, delta, reachMeta, storyFollow, storyLine } from './story'

type Contradiction = Learned['contradictions'][number]
type Question = Learned['questions'][number]

export const LEARNED_COPY = {
  title: 'What the Brain learned',
  eyebrow: 'This week in the Brain',
  week: 'This week',
  contradictions: 'Contradictions',
  noContradictions: 'Nothing contradicts the Brain',
  improvements: 'Improvements',
  noQuestions: 'No question asked by more than one person',
  noQuestionsBody:
    'When several people ask the same thing and the Brain has no answer, the question shows up here first.',
  noContradictionsBody:
    'When a new statement disagrees with what the Brain says, it shows up here with who said each version.',
  settled: 'Settled this week',
  noSettled: 'Nothing settled yet',
  noSettledBody: 'Decisions made here show up so people know they can ask about them.',
  grew: 'Where the Brain grew',
  taught: 'Who taught it',
  changes: 'Every change',
  noChanges: 'Nothing changed in the last 30 days.',
  noRefused: 'Nothing was refused in the last 30 days.',
  undo: 'Undo',
} as const

export const PAGE_SIZE = 25
export const CONTRADICTIONS_SHOWN = 5

export const DEFINITIONS = {
  learned:
    'New facts the Brain stored this week, from what people taught or corrected in their conversations.',
  corrected:
    'Facts the Brain already had whose statement changed this week, because someone said otherwise.',
  contradictions:
    'A new statement that disagrees with what the Brain says. It waits for people. With Brain autopilot on, it is settled by agreement: a version at least two people said, more than stood behind the stored fact and more than any other version, is applied. A fact a person already settled stays with people.',
  questionsShared:
    'Questions two or more people asked that the Brain could not answer. These are usually the decisions the business is wrestling with right now.',
  questionsSingle:
    'Questions one person asked that the Brain could not answer. They close on their own once a stored fact answers them.',
  missingData:
    'Facts that point at data the Brain cannot reach yet, such as a table or system that is not connected.',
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

function eventFacts(event: LearnedEvent, brand: string): Fact[] {
  const facts: Fact[] = []
  if (event.before) facts.push({ label: 'It used to say', value: event.before })
  if (event.decided_by) facts.push({ label: 'Decided by', value: event.decided_by })
  if (event.reason)
    facts.push({
      label: event.decided_by === brand ? `${brand}'s reason` : 'Reason',
      value: event.reason,
    })
  if (event.page) facts.push({ label: 'Brain page', value: <PageLink page={event.page} /> })
  if (event.sources.length) facts.push({ label: 'Came from', value: <Sources event={event} /> })
  return facts
}

function EventPanel({
  event,
  brand,
  onUndo,
}: {
  event: LearnedEvent
  brand: string
  onUndo: (event: LearnedEvent) => void
}) {
  return (
    <>
      <FactList layout="stacked" label={`About “${event.fact}”`} facts={eventFacts(event, brand)} />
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
    brand,
    cut,
  }: {
    selected: string | null
    onSelect: (id: string | null) => void
    onUndo: (event: LearnedEvent) => void
    empty: string
    now: Date
    page: number
    brand: string
    cut: boolean
  },
) {
  const last = Math.max(1, Math.ceil(events.length / PAGE_SIZE))
  const shownPage = Math.min(Math.max(page, 1), last)
  const shown = events.slice((shownPage - 1) * PAGE_SIZE, shownPage * PAGE_SIZE)
  const current = shown.find((event) => event.id === selected) ?? null
  return (
    <>
      <ActivityList<LearnedEvent>
        search={{
          debt: 'The feed is split into pages in the browser; a search has to filter before paging, which this page does not do yet.',
        }}
        layout="feed"
        label={LEARNED_COPY.changes}
        items={shown}
        id={eventId}
        moment={eventMoment}
        status={eventStatus}
        title={eventTitle}
        tag={eventTag}
        selectedId={current?.id ?? null}
        selectedPanel={
          current ? <EventPanel event={current} brand={brand} onUndo={onUndo} /> : undefined
        }
        onActivate={(event) => onSelect(event.id === selected ? null : event.id)}
        emptyMessage={empty}
        now={now}
        clamp={2}
      />
      <Pager
        label="Pages of changes"
        page={shownPage}
        range={{
          total: events.length,
          pageSize: PAGE_SIZE,
          noun: cut ? 'newest changes' : 'changes',
        }}
      />
    </>
  )
}

function contradictionFacts(row: Contradiction): Fact[] {
  const currentBy = row.current_by ?? []
  const newerBy = row.newer_by ?? []
  return [
    {
      label: currentBy.length
        ? `In the Brain now, from ${currentBy.join(' and ')}`
        : 'In the Brain now',
      value: row.current ?? '',
    },
    {
      label: newerBy.length ? `New, from ${newerBy.join(' and ')}` : 'New statement',
      value: row.newer ?? '',
    },
    { label: 'Why it matters', value: reachMeta(row) || 'Raised this week' },
    ...(row.settle_url
      ? []
      : [{ label: 'Who settles it', value: 'The people behind each version, or an admin' }]),
  ]
}

function ContradictionSides({ row, open }: { row: Contradiction; open: (href: string) => void }) {
  const settle = row.settle_url
  return (
    <>
      <FactList layout="stacked" label={row.question} facts={contradictionFacts(row)} />
      {settle ? (
        <Button variant="primary" onClick={() => open(settle)}>
          Settle it
        </Button>
      ) : null}
    </>
  )
}

function ContradictionLead({ row, open }: { row: Contradiction; open: (href: string) => void }) {
  return (
    <LandingCard
      title={row.question}
      link={row.page ? { label: 'Open in the Brain', href: row.page.url } : undefined}
    >
      <ContradictionSides row={row} open={open} />
    </LandingCard>
  )
}

function contradictionRows(
  rows: Contradiction[],
  now: Date,
  open: (href: string) => void,
  opened: string | null,
  toggle: (id: string) => void,
): ActivityItem[] {
  return rows.map((row) => {
    const page = row.page
    return {
      id: row.id,
      tone: row.settle_url ? 'needs-you' : 'waiting',
      title: row.question,
      context: reachMeta(row) || undefined,
      when: row.last_seen ? momentText(row.last_seen, now) : undefined,
      open: opened === row.id,
      onToggle: () => toggle(row.id),
      panel: <ContradictionSides row={row} open={open} />,
      menu: page ? [{ label: 'Open in the Brain', onSelect: () => open(page.url) }] : undefined,
    }
  })
}

function questionRows(rows: Question[], now: Date, open: (href: string) => void) {
  return rows.map((row) => ({
    id: row.id,
    tone: 'ready' as const,
    title: row.title,
    context: [reachMeta(row), row.who_decides ? `${row.who_decides} decides` : null]
      .filter(Boolean)
      .join(' · '),
    when: row.last_seen ? momentText(row.last_seen, now) : undefined,
    onOpen: () => open(row.href),
  }))
}

function improvementCards(improvements: NonNullable<Learned['improvements']>) {
  const shared = improvements.questions_shared
  const single = improvements.questions_single
  const questions = shared != null && single != null
  return (
    <MetricCardGrid label={LEARNED_COPY.improvements} columns={questions ? 3 : undefined}>
      {questions ? (
        <>
          <MetricCard
            label="Asked by several people"
            info={DEFINITIONS.questionsShared}
            value={shared}
            href={QUESTIONS_PATH}
          />
          <MetricCard label="Asked once" info={DEFINITIONS.questionsSingle} value={single} />
        </>
      ) : null}
      <MetricCard
        label="Missing data"
        info={DEFINITIONS.missingData}
        value={improvements.missing_data}
        href={SOURCE_GAPS_PATH}
      />
    </MetricCardGrid>
  )
}

function weekCards(data: Learned) {
  const { week, last_week: before, daily } = data
  return (
    <MetricCardGrid label={LEARNED_COPY.week} columns={4}>
      <MetricCard
        label="Learned"
        info={data.events_cut ? `${DEFINITIONS.learned} ${CUT_NOTE}` : DEFINITIONS.learned}
        value={week.learned}
        delta={data.events_cut ? undefined : delta(week.learned, before.learned)}
        spark={daily.map((d) => d.learned)}
      />
      <MetricCard
        label="Corrected"
        info={data.events_cut ? `${DEFINITIONS.corrected} ${CUT_NOTE}` : DEFINITIONS.corrected}
        value={week.changed}
        delta={data.events_cut ? undefined : delta(week.changed, before.changed)}
        spark={daily.map((d) => d.changed)}
      />
      <MetricCard
        label="Contradictions"
        info={DEFINITIONS.contradictions}
        value={week.contradictions_open}
      />
      <MetricCard label="Settled" info={DEFINITIONS.settled} value={data.settled.length} />
    </MetricCardGrid>
  )
}

export function learnedLead(data: Learned, brand: string): string {
  const follow = storyFollow(data)
  const line = storyLine(data, brand)
  return follow ? `${line} ${follow}` : line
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
    brand,
    onSelect,
    navigate,
  }: {
    selected: string | null
    page: number
    brand: string
    onSelect: (id: string | null) => void
    navigate: (href: string) => void
  },
) {
  const client = useMemo(() => brainLearnedApi(api), [api])
  const queryClient = useQueryClient()
  const [undoing, setUndoing] = useState<LearnedEvent | null>(null)
  const [allContradictions, setAllContradictions] = useState(false)
  const [openedContradiction, setOpenedContradiction] = useState<string | null>(null)
  const query = useQuery({
    queryKey: [...LEARNED_QUERY_KEY, 30],
    queryFn: () => client.learned(30),
  })
  const undo = useMutation({
    mutationFn: (event: LearnedEvent) => client.undo(event.item_id ?? '', event.revision),
    onSuccess: () => {
      toast.success('Undone. The Brain no longer uses this fact.')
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
      body="Answers stop using this fact for everyone and it leaves the Brain pages. Its history stays in the Brain's records."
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
    const feedProps = {
      selected,
      onSelect,
      onUndo: setUndoing,
      now,
      page,
      brand,
      cut: data.events_cut ?? false,
    }
    const changes = eventFeed(
      data.events.filter((event) => event.kind !== 'refused'),
      { ...feedProps, empty: LEARNED_COPY.noChanges },
    )
    const [lead, ...rest] = data.contradictions
    const shownRest = allContradictions ? rest : rest.slice(0, CONTRADICTIONS_SHOWN - 1)
    const hiddenCount = rest.length - shownRest.length
    return (
      <>
        {weekCards(data)}
        <LandingSection
          id="contradictions"
          title={LEARNED_COPY.contradictions}
          count={data.contradictions.length}
        >
          {lead ? (
            <ContradictionLead row={lead} open={open} />
          ) : (
            <SectionEmpty icon={<CheckCheck />} title={LEARNED_COPY.noContradictions}>
              {LEARNED_COPY.noContradictionsBody}
            </SectionEmpty>
          )}
          {shownRest.length ? (
            <ActivityList
              search={{
                debt: 'Shows the first contradictions behind Show all; a search has to cover the hidden ones too.',
              }}
              label={LEARNED_COPY.contradictions}
              layout="table"
              items={contradictionRows(shownRest, now, open, openedContradiction, (id) =>
                setOpenedContradiction((was) => (was === id ? null : id)),
              )}
            />
          ) : null}
          {hiddenCount > 0 || allContradictions ? (
            <ButtonInline color="link" onClick={() => setAllContradictions(!allContradictions)}>
              {allContradictions
                ? 'Show fewer'
                : `Show all ${pluralize(data.contradictions.length, 'contradiction')}`}
            </ButtonInline>
          ) : null}
        </LandingSection>
        {data.improvements ? (
          <LandingSection id="improvements" title={LEARNED_COPY.improvements}>
            {improvementCards(data.improvements)}
            {data.questions.length ? (
              <ActivityList
                search={{
                  debt: 'Shows the ten most asked questions; the Brain page has no search over the rest.',
                }}
                label="Questions asked by several people"
                items={questionRows(data.questions, now, open)}
              />
            ) : data.improvements.questions_shared == null ? null : (
              <SectionEmpty icon={<Users />} title={LEARNED_COPY.noQuestions}>
                {LEARNED_COPY.noQuestionsBody}
              </SectionEmpty>
            )}
          </LandingSection>
        ) : null}
        <LandingCardGrid>
          <LandingCard title={LEARNED_COPY.settled} count={data.settled.length || undefined}>
            {data.settled.length ? (
              <ActivityList
                search={{ text: activityText, noun: { one: 'answer', other: 'answers' } }}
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
                search={{ text: activityText, noun: { one: 'page', other: 'pages' } }}
                label={LEARNED_COPY.grew}
                items={data.pages.map((page) => ({
                  id: page.url,
                  tone: 'ready' as const,
                  title: page.title,
                  context: pluralize(page.facts, 'new fact'),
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
                search={{ text: activityText, noun: { one: 'person', other: 'people' } }}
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
                  title: `What ${brand} refused`,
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
