import { ChevronDownIcon, ChevronRightIcon } from '@keboola/design/icons'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { ListRow } from './ListRow'
import { groupByPeriod, momentText, sinceWord, toDate, type MomentInput } from './moment'
import { StateView } from './StateView'
import { StatusMark } from './StatusMark'
import { isMutedTone, STATUS_WORDS, type StatusTone } from './statusWords'
import type { QuickFilter } from './quickFilter'

export interface FeedStatus {
  tone: StatusTone
  label?: string
}

export interface ActivityFeedProps<T> {
  label: string
  layout: 'feed'
  items: readonly T[]
  search: QuickFilter<T>
  id: (item: T) => string
  moment: (item: T) => MomentInput
  status: (item: T) => FeedStatus
  title: (item: T) => ReactNode
  sub?: (item: T) => ReactNode
  tag?: (item: T) => string | undefined
  foldKey?: (item: T) => string | null | undefined
  selectedId?: string | null
  selectedPanel?: ReactNode
  onActivate: (item: T) => void
  now?: Date
  loading?: boolean
  loadingMessage?: string
  emptyMessage?: string
  limit?: number
  grouped?: boolean
  clamp?: number
}

type Entry<T> = { kind: 'item'; item: T } | { kind: 'fold'; id: string; items: T[] }

const stamp = (value: MomentInput) => toDate(value)?.getTime() ?? 0

function entriesOf<T>(
  items: readonly T[],
  moment: (item: T) => MomentInput,
  id: (item: T) => string,
  foldKey: ((item: T) => string | null | undefined) | undefined,
): Entry<T>[] {
  const sorted = [...items].sort((a, b) => stamp(moment(b)) - stamp(moment(a)))
  const entries: Entry<T>[] = []
  for (const item of sorted) {
    const key = foldKey?.(item)
    const last = entries[entries.length - 1]
    const lastItem = last ? (last.kind === 'item' ? last.item : last.items[0]!) : undefined
    if (key && last && lastItem !== undefined && foldKey?.(lastItem) === key) {
      if (last.kind === 'fold') last.items.push(item)
      else
        entries[entries.length - 1] = { kind: 'fold', id: id(last.item), items: [last.item, item] }
      continue
    }
    entries.push({ kind: 'item', item })
  }
  return entries
}

const wordOf = ({ tone, label }: FeedStatus) => label ?? STATUS_WORDS[tone]

function FeedRow<T>({
  props,
  item,
  withDay,
  tabbable,
  now,
}: {
  props: ActivityFeedProps<T>
  item: T
  withDay?: boolean
  tabbable: boolean
  now: Date
}) {
  const ref = useRef<HTMLButtonElement>(null)
  const id = props.id(item)
  const selected = id === props.selectedId
  useEffect(() => {
    if (selected) ref.current?.scrollIntoView?.({ block: 'nearest' })
  }, [selected])
  const status = props.status(item)
  const panel = selected && props.selectedPanel ? props.selectedPanel : null
  const listRow = (
    <ListRow
      ref={ref}
      role="option"
      selected={selected}
      tabIndex={tabbable ? 0 : -1}
      data-activity-id={id}
      muted={isMutedTone(status.tone) || status.tone === 'stopped'}
      clamp={panel ? undefined : props.clamp}
      mark={
        <StatusMark
          tone={status.tone}
          label={status.label}
          compact
          className="activity-feed__glyph"
        />
      }
      title={withDay ? momentText(props.moment(item), now, { withDay }) : props.title(item)}
      note={props.tag?.(item)}
      meta={withDay ? undefined : momentText(props.moment(item), now)}
      onClick={() => props.onActivate(item)}
      expanded={props.selectedPanel !== undefined ? selected : undefined}
    />
  )
  if (!panel) return listRow
  return (
    <div className="activity-feed__open" role="group" aria-label={props.title(item)?.toString()}>
      {listRow}
      <div className="activity-feed__panel">{panel}</div>
    </div>
  )
}

export function ActivityFeed<T>(props: ActivityFeedProps<T>) {
  const { items, id, moment, status, sub, tag, foldKey, selectedId, label } = props
  const now = props.now ?? new Date()
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const list = useRef<HTMLDivElement>(null)
  const { limit, grouped = true } = props
  const entries = useMemo(
    () => entriesOf(items, moment, id, foldKey).slice(0, limit),
    [items, moment, id, foldKey, limit],
  )
  const periods = grouped
    ? groupByPeriod(
        entries,
        (entry) => moment(entry.kind === 'item' ? entry.item : entry.items[0]!),
        now,
      )
    : [{ label: '', items: entries }]

  if (props.loading) {
    return <StateView state="loading" message={props.loadingMessage ?? 'Loading…'} />
  }
  if (items.length === 0) {
    return <StateView state="empty" message={props.emptyMessage ?? 'Nothing here yet'} />
  }

  const isOpen = (entry: Entry<T> & { kind: 'fold' }) =>
    open.has(entry.id) || entry.items.some((item) => id(item) === selectedId)
  const focusable: string[] = entries.flatMap((entry) =>
    entry.kind === 'item'
      ? [id(entry.item)]
      : [`fold:${entry.id}`, ...(isOpen(entry) ? entry.items.map(id) : [])],
  )
  const stop = selectedId && focusable.includes(selectedId) ? selectedId : focusable[0]

  const move = (event: KeyboardEvent) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const rows = Array.from(
      list.current?.querySelectorAll<HTMLElement>('[role="option"], [data-feed-fold]') ?? [],
    )
    const next =
      rows[
        rows.indexOf(document.activeElement as HTMLElement) + (event.key === 'ArrowDown' ? 1 : -1)
      ]
    if (!next) return
    event.preventDefault()
    next.focus()
  }

  const toggle = (key: string) =>
    setOpen((prev) => {
      const next = new Set(prev)
      if (!next.delete(key)) next.add(key)
      return next
    })

  const row = (item: T, withDay = false) => (
    <FeedRow
      key={id(item)}
      props={props}
      item={item}
      withDay={withDay}
      tabbable={id(item) === stop}
      now={now}
    />
  )

  return (
    <div ref={list} className="activity-feed" role="listbox" aria-label={label} onKeyDown={move}>
      {periods.map((period) => (
        <section
          key={period.label}
          className="activity-feed__period"
          aria-label={period.label || undefined}
        >
          {period.label ? <h3 className="activity-feed__period-head">{period.label}</h3> : null}
          {period.items.map((entry) => {
            if (entry.kind === 'item') return row(entry.item)
            const expanded = isOpen(entry)
            const Chevron = expanded ? ChevronDownIcon : ChevronRightIcon
            const head = entry.items[0]!
            const headStatus = status(head)
            const oldest = entry.items[entry.items.length - 1]!
            const words = `${wordOf(headStatus)} ${entry.items.length} times in a row, since ${sinceWord(moment(oldest), now)}`
            const reason = sub?.(head)
            return (
              <div
                key={entry.id}
                className="activity-feed__fold"
                role="group"
                aria-label={`${words}${typeof reason === 'string' ? `. ${reason}` : ''}`}
              >
                <ListRow
                  data-feed-fold=""
                  tabIndex={stop === `fold:${entry.id}` ? 0 : -1}
                  tone={headStatus.tone === 'failed' ? 'danger' : undefined}
                  expanded={expanded}
                  mark={
                    <StatusMark
                      tone={headStatus.tone}
                      label={headStatus.label}
                      compact
                      className="activity-feed__glyph"
                    />
                  }
                  title={words}
                  sub={reason}
                  clamp={props.clamp}
                  note={tag?.(head)}
                  meta={momentText(moment(head), now)}
                  trailing={<Chevron aria-hidden size={14} />}
                  onClick={() => toggle(entry.id)}
                />
                {expanded ? entry.items.map((item) => row(item, true)) : null}
              </div>
            )
          })}
        </section>
      ))}
    </div>
  )
}
