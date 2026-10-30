import { Button, ButtonInline, Skeleton } from '@keboola/design'
import { ExternalLink, RefreshCw, Sparkles } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, clock, shortDate, toDate } from '../../patterns'
import { FactList, type Fact } from '../../patterns/FactList'
import { ReadMore } from '../../patterns/ReadMore'
import { ResourceChip, type ResourceChipLogo } from '../../patterns/ResourceChip'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { toast } from '../../patterns/toast'
import { askInChat, type ChatAbout } from '../../patterns/askHandoff'
import { McpIcon, mcpLogoSrc } from '../mcp-sources/McpIcon'
import type { DayBrief, homeDashboardApi } from './api'
import { CALENDAR_SLUG, LINEAR_SLUG, briefLabel } from './model'
import { canJoin, type DayItem } from './dayModel'
import { FactBadge } from './FactBadge'
import { IssueSections } from './IssueDetails'
import { useLivePins } from './livePins'
import { meetingFact, taskFact } from './rowFacts'
import { tileLabel, tileView } from './tileView'
import { dayStamp } from './urgent'

type Client = ReturnType<typeof homeDashboardApi>
export type PanelItem = Extract<DayItem, { kind: 'meeting' }> | Extract<DayItem, { kind: 'task' }>
type Meeting = Extract<DayItem, { kind: 'meeting' }>

const PEOPLE_SHOWN = 6
const NUMBERS_SENT = 8

const SOURCE_WORD: Record<PanelItem['kind'], string> = { meeting: 'Calendar', task: 'Linear' }

const SOURCE_LOGO: Record<string, ResourceChipLogo> = {
  meeting: { src: mcpLogoSrc(CALENDAR_SLUG), seed: CALENDAR_SLUG },
  previous: { src: mcpLogoSrc(CALENDAR_SLUG), seed: CALENDAR_SLUG },
  issue: { src: mcpLogoSrc(LINEAR_SLUG), seed: LINEAR_SLUG },
}

const STATE_LINE: Partial<Record<DayBrief['state'], (source: string) => string>> = {
  not_connected: (source) => `Connect ${source} to prepare a brief.`,
  expired: (source) => `Sign in to ${source} again to prepare a brief.`,
  unavailable: (source) => `${source} can’t be read for a brief from here.`,
}

interface Opened {
  item: PanelItem
  prepare: boolean
  from: HTMLElement | null
}

const DayPanelContext = createContext<((item: PanelItem, prepare?: boolean) => void) | null>(null)

export function useOpenDayItem() {
  return useContext(DayPanelContext)
}

export function DayPanelProvider({ client, children }: { client: Client; children: ReactNode }) {
  const [opened, setOpened] = useState<Opened | null>(null)
  const open = (item: PanelItem, prepare = false) =>
    setOpened({
      item,
      prepare,
      from: document.activeElement instanceof HTMLElement ? document.activeElement : null,
    })
  const close = () => {
    const from = opened?.from
    setOpened(null)
    if (from) setTimeout(() => from.isConnected && from.focus())
  }
  return (
    <DayPanelContext.Provider value={open}>
      {children}
      {opened && (
        <DayPanel
          key={opened.item.id}
          client={client}
          item={opened.item}
          prepare={opened.prepare}
          onClose={close}
        />
      )}
    </DayPanelContext.Provider>
  )
}

const briefKey = (item: PanelItem, now: Date) =>
  ['home-dashboard', 'brief', item.id, dayStamp(now)] as const

const feedId = (item: PanelItem) => item.id.slice(item.id.indexOf(':') + 1)

const briefable = (item: PanelItem) =>
  item.kind === 'task' || (!item.allDay && (item.about?.attendees?.length ?? 0) > 0)

function span(item: Meeting) {
  if (item.allDay) return 'All day'
  const from = toDate(item.start)
  const to = toDate(item.end)
  return from ? [clock(from), to ? clock(to) : null].filter(Boolean).join('–') : ''
}

function people(names: string[] | undefined) {
  if (!names?.length) return null
  const shown = names.slice(0, PEOPLE_SHOWN).join(', ')
  return names.length > PEOPLE_SHOWN ? `${shown} and ${names.length - PEOPLE_SHOWN} more` : shown
}

function facts(item: PanelItem, now: Date): Fact[] {
  if (item.kind === 'meeting') {
    const about = item.about
    return [
      { label: 'With you', value: people(about?.attendees) },
      { label: 'Organizer', value: about?.organizer },
      { label: 'Where', value: about?.location },
    ].filter((fact) => fact.value)
  }
  const about = item.about
  const due = toDate(item.due)
  return [
    { label: 'Status', value: about?.status },
    { label: 'Due', value: due ? shortDate(due, now) : null },
    { label: 'Project', value: about?.project },
    { label: 'Labels', value: about?.labels?.join(', ') },
  ].filter((fact) => fact.value)
}

const withoutHeading = (text: string) => text.replace(/^\s*(agenda|description)\s*:?\s*\n/i, '')

function numbersFor(pins: ReturnType<typeof useLivePins>['pins']) {
  return pins
    .flatMap((pin) => {
      if (!pin.available || !pin.last_value) return []
      const { state } = tileView(pin.last_value)
      if (state.kind !== 'ready') return []
      return [
        {
          label: tileLabel(pin.query_name, pin.query_description),
          value: state.value,
          change: state.change?.text ?? null,
        },
      ]
    })
    .slice(0, NUMBERS_SENT)
}

function chatAbout(item: PanelItem, brief: DayBrief | undefined): ChatAbout | undefined {
  const bullets = brief?.state === 'ready' ? brief.bullets.map((b) => b.text) : []
  if (!item.about) return undefined
  return bullets.length > 0 ? { ...item.about, brief: bullets } : item.about
}

function BriefBody({
  brief,
  pending,
  refreshing,
  error,
  onPrepare,
  item,
}: {
  brief: DayBrief | undefined
  pending: boolean
  refreshing: boolean
  error: unknown
  onPrepare: () => void
  item: PanelItem
}) {
  if (pending)
    return (
      <div className="tw:flex tw:flex-col tw:gap-2" aria-busy="true">
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Reading your {item.kind === 'meeting' ? 'calendar, Linear' : 'Linear, calendar'} and Home
          numbers…
        </p>
        <Skeleton className="tw:h-4 tw:w-full" />
        <Skeleton className="tw:h-4 tw:w-4/5" />
      </div>
    )
  if (error)
    return (
      <SectionFailed
        title={
          error instanceof ApiError && error.status === 429
            ? 'That’s a lot of briefs in a minute. Try again shortly.'
            : 'The brief couldn’t be prepared.'
        }
        onRetry={onPrepare}
      />
    )
  if (!brief)
    return (
      <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {item.kind === 'meeting'
            ? 'Agnes reads the last time you met, your related Linear issues and your Home numbers.'
            : 'Where this stands and what to do next, from the issue, its comments and today’s meetings.'}{' '}
          Only you see it.
        </p>
        <Button variant="secondary" size="small" onClick={onPrepare}>
          <Sparkles size={14} aria-hidden />
          Prepare a brief
        </Button>
      </div>
    )
  if (brief.state !== 'ready') {
    if (brief.state === 'error')
      return (
        <SectionFailed
          title={brief.message ?? 'The brief couldn’t be prepared.'}
          onRetry={onPrepare}
        />
      )
    const line = STATE_LINE[brief.state]?.(item.source.name) ?? brief.message
    const href = item.source.connectHref
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {line}{' '}
        {href && STATE_LINE[brief.state] && (
          <AppLink href={href} className="landing-card__link">
            {brief.state === 'not_connected' ? 'Connect' : 'Sign in'}
          </AppLink>
        )}
      </p>
    )
  }
  if (brief.bullets.length === 0)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {brief.compared
          ? 'Nothing new since last time.'
          : item.kind === 'meeting'
            ? 'Nothing beyond what’s above. No earlier meeting or related issues found.'
            : 'Nothing beyond what’s above. No meeting today mentions it.'}
      </p>
    )
  const source = new Map(brief.sources.map((s) => [s.id, s]))
  return (
    <ul
      className="tw:m-0 tw:flex tw:list-disc tw:flex-col tw:gap-3 tw:pl-5"
      style={refreshing ? { opacity: 0.5 } : undefined}
      aria-busy={refreshing || undefined}
    >
      {brief.bullets.map((bullet, i) => (
        <li key={i} className="tw:text-sm">
          <span>{bullet.text}</span>
          <span className="tw:mt-1 tw:flex tw:flex-wrap tw:gap-1">
            {bullet.sources.map((id) => {
              const s = source.get(id)
              if (!s) return null
              const logo = SOURCE_LOGO[s.kind]
              return (
                <ResourceChip
                  key={id}
                  kind="data"
                  glyph={logo ? undefined : 'metric'}
                  logo={logo}
                  name={s.label}
                  href={s.url ?? undefined}
                  neutral
                  size="sm"
                />
              )
            })}
          </span>
        </li>
      ))}
    </ul>
  )
}

function DayPanel({
  client,
  item,
  prepare,
  onClose,
}: {
  client: Client
  item: PanelItem
  prepare: boolean
  onClose: () => void
}) {
  const now = new Date()
  const key = briefKey(item, now)
  const queryClient = useQueryClient()
  const live = useLivePins(client)
  const [requested, setRequested] = useState(
    (prepare && briefable(item)) || queryClient.getQueryData(key) !== undefined,
  )
  const ask = (fresh: boolean) =>
    client.brief({
      kind: item.kind === 'meeting' ? 'meeting' : 'issue',
      id: feedId(item),
      fresh,
      numbers: numbersFor(live.pins),
    })
  const brief = useQuery({
    queryKey: key,
    queryFn: () => ask(false),
    enabled: requested && live.settled,
    staleTime: Infinity,
    gcTime: 12 * 60 * 60_000,
    retry: false,
  })
  const [refreshing, setRefreshing] = useState(false)
  const refresh = () => {
    setRefreshing(true)
    ask(true)
      .then((next) => {
        if (next.state === 'ready') queryClient.setQueryData(key, next)
        else
          toast.error(
            next.message ?? 'The brief couldn’t be prepared again. The earlier one is kept.',
          )
      })
      .catch((error: unknown) =>
        toast.error(
          error instanceof ApiError && error.status === 429
            ? 'That’s a lot of briefs in a minute. Try again shortly.'
            : 'The brief couldn’t be prepared again. The earlier one is kept.',
        ),
      )
      .finally(() => setRefreshing(false))
  }
  const fact = item.kind === 'meeting' ? meetingFact(item, now) : taskFact(item, now)
  const join = item.kind === 'meeting' && canJoin(item, now) ? item.join : undefined
  const ready = brief.data?.state === 'ready' ? brief.data : undefined
  const prepared = toDate(ready?.prepared_at)
  const body = item.about?.description ? withoutHeading(item.about.description) : ''
  const open = item.action.href
  const question =
    item.kind === 'meeting'
      ? briefLabel(item.title)
      : `Help me with ${item.about?.key ? `${item.about.key}: ` : ''}${item.title}`
  const list = facts(item, now)
  const briefSection = (
    <SidePanelSection
      title="Brief"
      end={
        ready ? (
          <span className="tw:inline-flex tw:items-center tw:gap-2 tw:text-xs tw:text-muted-foreground">
            {prepared && `Prepared ${clock(prepared)}`}
            <ButtonInline
              onClick={refresh}
              disabled={refreshing}
              aria-label="Prepare the brief again"
            >
              <RefreshCw size={12} aria-hidden className={refreshing ? 'tw:animate-spin' : ''} />
              {refreshing ? 'Preparing…' : 'Refresh'}
            </ButtonInline>
          </span>
        ) : undefined
      }
    >
      <BriefBody
        brief={brief.data}
        pending={requested && (brief.isFetching || !live.settled) && !brief.data}
        refreshing={refreshing}
        error={brief.data ? null : brief.error}
        onPrepare={() => (requested ? void brief.refetch() : setRequested(true))}
        item={item}
      />
    </SidePanelSection>
  )
  return (
    <SidePanel
      open
      onOpenChange={(next) => !next && onClose()}
      title={item.title}
      subtitle={
        item.kind === 'meeting'
          ? `Today · ${span(item)}`
          : [item.about?.key, item.project].filter(Boolean).join(' · ')
      }
      lead={
        <McpIcon
          slug={item.source.slug}
          name={item.source.name}
          hasIcon={item.source.hasIcon}
          size={40}
        />
      }
      leadEnd={fact ? <FactBadge fact={fact} /> : undefined}
      closeLabel="Close"
      footer={
        <div className="tw:flex tw:flex-wrap tw:justify-end tw:gap-2">
          {open && (
            <Button asChild variant="secondary">
              <AppLink href={open} target="_blank" rel="noopener noreferrer">
                <ExternalLink size={14} aria-hidden />
                Open in {SOURCE_WORD[item.kind]}
              </AppLink>
            </Button>
          )}
          <Button
            variant={join ? 'secondary' : 'primary'}
            onClick={() => void askInChat(question, [], chatAbout(item, brief.data))}
          >
            <Sparkles size={14} aria-hidden />
            {item.kind === 'task' ? 'Help me' : 'Ask in chat'}
          </Button>
          {join && (
            <Button asChild>
              <AppLink href={join.href} target="_blank" rel="noopener noreferrer">
                <ExternalLink size={14} aria-hidden />
                Join
              </AppLink>
            </Button>
          )}
        </div>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-6 tw:pt-2 tw:pb-6">
        {item.kind === 'task' ? (
          <IssueSections client={client} item={item} now={now} brief={briefSection} />
        ) : (
          <>
            {list.length > 0 && <FactList facts={list} layout="columns" />}
            {body && (
              <SidePanelSection title={item.kind === 'meeting' ? 'Agenda' : 'Description'}>
                <ReadMore lines={6}>
                  <p className="tw:m-0 tw:whitespace-pre-line tw:text-sm">{body}</p>
                </ReadMore>
              </SidePanelSection>
            )}
            {briefable(item) && briefSection}
          </>
        )}
      </div>
    </SidePanel>
  )
}
