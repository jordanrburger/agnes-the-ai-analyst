import { Button, ButtonInline, Skeleton } from '@keboola/design'
import { ExternalLink, RefreshCw, Sparkles } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, useState, type ReactNode } from 'react'
import { AppLink, clock, shortDate, toDate } from '../../patterns'
import { FactList, type Fact } from '../../patterns/FactList'
import { ReadMore } from '../../patterns/ReadMore'
import { ResourceChip } from '../../patterns/ResourceChip'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { SidePanel, SidePanelSection } from '../../patterns/SidePanel'
import { askInChat, type ChatAbout } from '../../patterns/askHandoff'
import { McpIcon } from '../mcp-sources/McpIcon'
import type { DayBrief, homeDashboardApi } from './api'
import { canJoin, type DayItem } from './dayModel'
import { useLivePins } from './livePins'
import { briefLabel } from './model'
import { FactBadge } from './FactBadge'
import { meetingFact, taskFact } from './rowFacts'
import { tileLabel, tileView } from './tileView'

type Client = ReturnType<typeof homeDashboardApi>
export type PanelItem = Extract<DayItem, { kind: 'meeting' }> | Extract<DayItem, { kind: 'task' }>

const PEOPLE_SHOWN = 6
const NUMBERS_SENT = 8

const SOURCE_WORD: Record<PanelItem['kind'], string> = { meeting: 'Calendar', task: 'Linear' }

interface Opened {
  item: PanelItem
  prepare: boolean
}

const DayPanelContext = createContext<((item: PanelItem, prepare?: boolean) => void) | null>(null)

export function useOpenDayItem() {
  return useContext(DayPanelContext)
}

export function DayPanelProvider({ client, children }: { client: Client; children: ReactNode }) {
  const [opened, setOpened] = useState<Opened | null>(null)
  return (
    <DayPanelContext.Provider value={(item, prepare = false) => setOpened({ item, prepare })}>
      {children}
      {opened && (
        <DayPanel
          key={opened.item.id}
          client={client}
          item={opened.item}
          prepare={opened.prepare}
          onClose={() => setOpened(null)}
        />
      )}
    </DayPanelContext.Provider>
  )
}

const briefKey = (item: PanelItem) => ['home-dashboard', 'brief', item.id] as const

const feedId = (item: PanelItem) => item.id.slice(item.id.indexOf(':') + 1)

function span(item: Extract<DayItem, { kind: 'meeting' }>) {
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
      { label: 'People', value: people(about?.attendees) },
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
  failed,
  onPrepare,
  item,
}: {
  brief: DayBrief | undefined
  pending: boolean
  failed: boolean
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
  if (failed) return <SectionFailed title="The brief couldn’t be prepared." onRetry={onPrepare} />
  if (!brief)
    return (
      <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {item.kind === 'meeting'
            ? 'Agnes reads the last time you met, your related Linear issues and your Home numbers.'
            : 'Agnes reads the issue, today’s meetings that mention it and your Home numbers.'}{' '}
          Only you see it.
        </p>
        <Button variant="secondary" size="small" onClick={onPrepare}>
          <Sparkles size={14} aria-hidden />
          Prepare a brief
        </Button>
      </div>
    )
  if (brief.state !== 'ready')
    return brief.state === 'error' ? (
      <SectionFailed
        title={brief.message ?? 'The brief couldn’t be prepared.'}
        onRetry={onPrepare}
      />
    ) : (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{brief.message}</p>
    )
  if (brief.nothing_new || brief.bullets.length === 0)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Nothing new since last time.</p>
    )
  const source = new Map(brief.sources.map((s) => [s.id, s]))
  return (
    <ul className="tw:m-0 tw:flex tw:list-disc tw:flex-col tw:gap-3 tw:pl-5">
      {brief.bullets.map((bullet, i) => (
        <li key={i} className="tw:text-sm">
          <span>{bullet.text}</span>
          <span className="tw:mt-1 tw:flex tw:flex-wrap tw:gap-1">
            {bullet.sources.map((id) => {
              const s = source.get(id)
              return s ? (
                <ResourceChip
                  key={id}
                  kind="data"
                  glyph={s.kind === 'number' ? 'metric' : 'connection'}
                  name={s.label}
                  href={s.url ?? undefined}
                  neutral
                  size="sm"
                />
              ) : null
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
  const queryClient = useQueryClient()
  const live = useLivePins(client)
  const [requested, setRequested] = useState(
    prepare || queryClient.getQueryData(briefKey(item)) !== undefined,
  )
  const ask = (fresh: boolean) =>
    client.brief({
      kind: item.kind === 'meeting' ? 'meeting' : 'issue',
      id: feedId(item),
      fresh,
      numbers: numbersFor(live.pins),
    })
  const brief = useQuery({
    queryKey: briefKey(item),
    queryFn: () => ask(false),
    enabled: requested && live.settled,
    staleTime: Infinity,
    gcTime: 12 * 60 * 60_000,
    retry: false,
  })
  const refresh = () =>
    void queryClient.fetchQuery({
      queryKey: briefKey(item),
      queryFn: () => ask(true),
      staleTime: 0,
    })
  const fact = item.kind === 'meeting' ? meetingFact(item, now) : taskFact(item, now)
  const join = item.kind === 'meeting' && canJoin(item, now) ? item.join : undefined
  const ready = brief.data?.state === 'ready' ? brief.data : undefined
  const prepared = toDate(ready?.prepared_at)
  const body = item.about?.description
  const open = item.action.href
  const question =
    item.kind === 'meeting'
      ? briefLabel(item.title)
      : `Help me with ${item.about?.key ? `${item.about.key}: ` : ''}${item.title}`
  return (
    <SidePanel
      open
      onOpenChange={(next) => !next && onClose()}
      title={item.title}
      subtitle={item.kind === 'meeting' ? `Today · ${span(item)}` : item.project}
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
          {join && (
            <Button asChild variant="secondary">
              <AppLink href={join.href} target="_blank" rel="noopener noreferrer">
                Join
              </AppLink>
            </Button>
          )}
          <Button onClick={() => void askInChat(question, [], chatAbout(item, brief.data))}>
            {item.kind === 'meeting' ? 'Continue in chat' : 'Help me with this'}
          </Button>
        </div>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-6 tw:pb-6">
        {facts(item, now).length > 0 && <FactList facts={facts(item, now)} layout="columns" />}
        <SidePanelSection
          title="Brief"
          end={
            ready ? (
              <span className="tw:inline-flex tw:items-center tw:gap-2 tw:text-xs tw:text-muted-foreground">
                {prepared && `Prepared ${clock(prepared)}`}
                <ButtonInline onClick={refresh} aria-label="Prepare the brief again">
                  <RefreshCw size={12} aria-hidden />
                  Refresh
                </ButtonInline>
              </span>
            ) : undefined
          }
        >
          <BriefBody
            brief={brief.data}
            pending={requested && (brief.isFetching || !live.settled) && !brief.data}
            failed={brief.isError}
            onPrepare={() => (requested ? void brief.refetch() : setRequested(true))}
            item={item}
          />
        </SidePanelSection>
        {body && (
          <SidePanelSection title={item.kind === 'meeting' ? 'Agenda' : 'Description'}>
            <ReadMore lines={6}>
              <p className="tw:m-0 tw:whitespace-pre-line tw:text-sm">{body}</p>
            </ReadMore>
          </SidePanelSection>
        )}
      </div>
    </SidePanel>
  )
}
