import { Badge, Button } from '@keboola/design'
import { ChevronRightIcon } from '@keboola/design/icons'
import { useId, type ReactElement, type ReactNode } from 'react'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { AppLink } from './AppLink'
import { RowActions, type RowAction } from './RowActions'
import { StatusMark } from './StatusMark'
import type { StatusTone } from './statusWords'
import { ActivityFeed, type ActivityFeedProps } from './activityFeed'
import { QuickFiltered } from './LongList'
import { useQuickFilter, type QuickFilter } from './quickFilter'

interface ActivityItemBase {
  id: string
  tone: StatusTone
  title: string
  tag?: string
  context?: string
  contextHint?: string
  detail?: ReactNode
  when?: string
  current?: boolean
  href?: string
  outcome?: ReactNode
  outcomeTone?: StatusTone
  outcomeGlyph?: boolean
  outcomeDetail?: string
  quietActions?: boolean
  menuLabel?: string
  parties?: { from: ActivityParty; to: ActivityParty }
}

export interface ActivityParty {
  name: string
  mark?: ReactNode
}

export type ActivityItem = ActivityItemBase &
  (
    | {
        onOpen: () => void
        actions?: RowAction[]
        menu?: OverflowMenuItem[]
        panel?: never
        open?: never
        onToggle?: never
      }
    | {
        onOpen?: never
        actions?: RowAction[]
        menu?: OverflowMenuItem[]
        panel?: ReactNode
        open?: boolean
        onToggle?: () => void
      }
  )

export type ActivityRowItem = ActivityItem & {
  panel?: never
  open?: never
  onToggle?: never
} & ({ onOpen: () => void; actions?: never; menu?: never } | { onOpen?: never })

type Columns =
  | readonly [name: string, outcome: string, when: string]
  | readonly [from: string, to: string, name: string, outcome: string, when: string]

function split(columns: Columns | undefined) {
  if (!columns) return { lead: [] as string[], outcome: undefined, when: undefined }
  const outcome = columns[columns.length - 2]
  const when = columns[columns.length - 1]
  return { lead: columns.slice(0, -2), outcome, when }
}

function Party({ party, label }: { party: ActivityParty; label?: string }) {
  return (
    <span className="activity-row__party" title={party.name}>
      {label ? <span className="tw:sr-only">{`${label}: `}</span> : null}
      {party.mark ? <span className="activity-row__party-mark">{party.mark}</span> : null}
      <span className="activity-row__party-name">{party.name}</span>
    </span>
  )
}

export type { ActivityFeedProps, FeedStatus } from './activityFeed'

export type ActivityListProps =
  | {
      label: string
      layout: 'table'
      items: ActivityItem[]
      search: QuickFilter<ActivityItem>
      columns?: Columns
    }
  | {
      label: string
      layout?: 'rows' | 'compact'
      items: ActivityRowItem[]
      search: QuickFilter<ActivityRowItem>
      columns?: never
    }

export function activityText(item: ActivityItem): string[] {
  return [
    item.title,
    item.tag,
    item.context,
    item.when,
    typeof item.outcome === 'string' ? item.outcome : undefined,
    item.outcomeDetail,
    item.parties?.from.name,
    item.parties?.to.name,
  ].filter((part): part is string => Boolean(part))
}

function RowDot({ tone }: { tone: StatusTone }) {
  return (
    <span className="activity-row__dot" data-tone={tone}>
      <StatusMark bare tone={tone} />
    </span>
  )
}

function Buttons({ item }: { item: ActivityItem }) {
  return (
    <>
      {item.actions?.length ? (
        <span className="activity-row__actions" data-quiet={item.quietActions ? '' : undefined}>
          <RowActions actions={item.actions} />
        </span>
      ) : null}
      {item.menu?.length ? (
        <OverflowMenu
          label={item.menuLabel ?? `More for ${item.title}`}
          items={item.menu}
          variant="invisible"
        />
      ) : null}
    </>
  )
}

function Side({ item }: { item: ActivityItem }) {
  if (!item.when && !item.actions?.length && !item.menu?.length) return null
  return (
    <span className="activity-row__side">
      {item.when ? <span className="activity-row__when">{item.when}</span> : null}
      <Buttons item={item} />
    </span>
  )
}

function TableRow({ item, columns }: { item: ActivityItem; columns?: Columns }) {
  const panelId = useId()
  const heads = split(columns)
  const parties = item.parties ? (
    <>
      <Party
        party={item.parties.from}
        label={heads.lead.length === 3 ? heads.lead[0] : undefined}
      />
      <Party party={item.parties.to} label={heads.lead.length === 3 ? heads.lead[1] : undefined} />
    </>
  ) : null
  const name = (
    <span className="activity-row__main">
      <span className="activity-row__title">
        {item.title}
        {item.tag ? (
          <>
            {' '}
            <Badge variant="tag" color="gray-inverse">
              {item.tag}
            </Badge>
          </>
        ) : null}
      </span>
      {item.context ? (
        <span className="activity-row__context" title={item.contextHint}>
          {item.context}
        </span>
      ) : null}
      {item.detail ? <span className="activity-row__detail">{item.detail}</span> : null}
    </span>
  )
  const lead =
    item.onOpen && item.href ? (
      <Button variant="invisible" className="activity-row__toggle" asChild>
        <AppLink href={item.href}>
          <span aria-hidden />
          {parties}
          {name}
        </AppLink>
      </Button>
    ) : item.onOpen ? (
      <Button variant="invisible" className="activity-row__toggle" onClick={item.onOpen}>
        <span aria-hidden />
        {parties}
        {name}
      </Button>
    ) : item.onToggle ? (
      <Button
        variant="invisible"
        className="activity-row__toggle"
        aria-expanded={Boolean(item.open)}
        aria-controls={panelId}
        onClick={item.onToggle}
      >
        <ChevronRightIcon
          aria-hidden
          size={14}
          className="activity-row__chev"
          data-open={item.open ? '' : undefined}
        />
        {parties}
        {name}
      </Button>
    ) : (
      <span className="activity-row__toggle activity-row__toggle--static">
        <span aria-hidden />
        {parties}
        {name}
      </span>
    )
  return (
    <>
      <div
        className="activity-row activity-row--table"
        data-current={item.current ? '' : undefined}
        data-open={item.open ? '' : undefined}
      >
        {lead}
        <span className="activity-row__meta">
          <span className="activity-row__cell activity-row__cell--outcome">
            {heads.outcome && item.outcome ? (
              <span className="tw:sr-only">{`${heads.outcome}: `}</span>
            ) : null}
            {item.outcome ? (
              <StatusMark
                bare
                tone={item.outcomeTone ?? item.tone}
                glyph={item.outcomeGlyph}
                className="activity-row__mark"
              />
            ) : null}
            {item.outcome ? <span className="activity-row__outcome">{item.outcome}</span> : null}
            {item.outcome && item.outcomeDetail ? (
              <>
                {' '}
                <span className="activity-row__outcome-detail">{`· ${item.outcomeDetail}`}</span>
              </>
            ) : null}
          </span>
          <span className="activity-row__cell activity-row__cell--when">
            {heads.when && item.when ? (
              <span className="activity-row__label">{`${heads.when}: `}</span>
            ) : null}
            {item.when}
          </span>
        </span>
        <span className="activity-row__cell activity-row__cell--actions" data-avoid-pill>
          <Buttons item={item} />
        </span>
      </div>
      {item.open && item.panel ? (
        <div className="activity-row__panel" id={panelId}>
          {item.panel}
        </div>
      ) : null}
    </>
  )
}

function Row({ item }: { item: ActivityItem }) {
  const text = (
    <>
      <RowDot tone={item.tone} />
      <span className="activity-row__main">
        <span className="activity-row__title">
          {item.title}
          {item.context ? (
            <span className="activity-row__context" title={item.contextHint}>
              {item.context}
            </span>
          ) : null}
        </span>
        {item.detail ? <span className="activity-row__detail">{item.detail}</span> : null}
      </span>
    </>
  )
  const side = <Side item={item} />
  if (item.onOpen && item.href) {
    return (
      <Button
        variant="invisible"
        className="activity-row activity-row--open"
        data-current={item.current ? '' : undefined}
        aria-label={[item.title, item.context, item.when].filter(Boolean).join(', ')}
        asChild
      >
        <AppLink href={item.href}>
          {text}
          {side}
        </AppLink>
      </Button>
    )
  }
  if (item.onOpen) {
    return (
      <Button
        variant="invisible"
        className="activity-row activity-row--open"
        data-current={item.current ? '' : undefined}
        aria-label={[item.title, item.context, item.when].filter(Boolean).join(', ')}
        onClick={item.onOpen}
      >
        {text}
        {side}
      </Button>
    )
  }
  return (
    <div className="activity-row" data-current={item.current ? '' : undefined}>
      {text}
      {side}
    </div>
  )
}

export function ActivityList<T>(props: ActivityFeedProps<T>): ReactElement
export function ActivityList(props: ActivityListProps): ReactElement
export function ActivityList(props: ActivityListProps | ActivityFeedProps<unknown>): ReactElement {
  if (props.layout === 'feed') return <FilteredFeed {...props} />
  return <ActivityRows {...props} />
}

function FilteredFeed<T>(props: ActivityFeedProps<T>) {
  const filter = useQuickFilter(props.items, props.search)
  return (
    <QuickFiltered filter={filter}>
      <ActivityFeed {...props} items={filter.found} />
    </QuickFiltered>
  )
}

function ActivityRows(props: ActivityListProps) {
  if (props.layout === 'table') return <Rows {...props} />
  return <Rows {...props} layout={props.layout ?? 'rows'} />
}

function Rows<I extends ActivityItem>({
  label,
  layout,
  columns,
  items: all,
  search,
}: {
  label: string
  layout: 'table' | 'rows' | 'compact'
  columns?: Columns
  items: I[]
  search: QuickFilter<I>
}) {
  const filter = useQuickFilter(all, search)
  const items = filter.found
  const heads = split(columns)
  const withParties = layout === 'table' && all.some((item) => item.parties)
  return (
    <QuickFiltered filter={filter}>
      <div
        className="activity-list-wrap"
        data-layout={layout}
        data-parties={withParties ? '' : undefined}
      >
        <div className="activity-list-grid">
          {layout === 'table' && columns ? (
            <div
              className="activity-row activity-row--table activity-row--head"
              aria-hidden
              data-avoid-pill
            >
              <span className="activity-row__toggle activity-row__toggle--static">
                <span />
                {heads.lead.map((head) => (
                  <span key={head}>{head}</span>
                ))}
              </span>
              <span className="activity-row__meta">
                <span className="activity-row__cell">{heads.outcome}</span>
                <span className="activity-row__cell">{heads.when}</span>
              </span>
              <span className="activity-row__cell" />
            </div>
          ) : null}
          <ul className="activity-list" aria-label={label} data-layout={layout}>
            {items.map((item) => (
              <li
                key={item.id}
                data-activity-id={item.id}
                data-open={layout === 'table' && item.open ? '' : undefined}
                data-current={layout === 'table' && item.current ? '' : undefined}
              >
                {layout === 'table' ? (
                  <TableRow item={item} columns={columns} />
                ) : (
                  <Row item={item} />
                )}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </QuickFiltered>
  )
}
