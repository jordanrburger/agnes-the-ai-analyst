import {
  Badge,
  Button,
  Collapsible,
  SearchInput,
  Select,
  Tabs,
  TabsContent,
  Tooltip,
} from '@keboola/design'
import {
  ArrowDown,
  ArrowUp,
  CalendarDays,
  ChartColumn,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleDot,
  Columns3,
  Copy,
  Download,
  ExternalLink,
  Gauge,
  History,
  List,
  ListChecks,
  ListOrdered,
  MessageSquare,
  Maximize2,
  Table2,
} from '@keboola/design/icons'
import { Fragment, memo, useMemo, useState, type ReactNode } from 'react'
import {
  ChatCaption,
  ChatChecklist,
  ChatCompare,
  ChatFlowSteps,
  ChatMetrics,
  ChatProgressList,
  ChatSchedule,
  ChatThingList,
  ChatTimeline,
  ChatView,
  ChatViewBar,
  ChatViewControl,
  ChatViewEmpty,
  ChatViewFrame,
  ChatViewNote,
  ChatViewTable,
  type ChatProgressTone,
  type ChatTimelineState,
  type ChatViewSort,
} from '../../../patterns'
import { AppLink } from '../../../patterns/AppLink'
import { DeltaChip, type DeltaMovement, type DeltaTone } from '../../../patterns/DeltaChip'
import { Markdown } from '../../../patterns/markdown'
import { diagramViewerAction } from '../../../patterns/ProseBlocks'
import { diagramFullScreenOn } from '../../../patterns/diagramFullScreen'
import { Note } from '../../../patterns/Note'
import { DialogShell } from '../../../patterns/DialogShell'
import { Segmented } from '../../../patterns/Segmented'
import { StateView } from '../../../patterns/StateView'
import { formatNumber } from '../../../patterns/numberFormat'
import { formatAbsolute } from '../../../patterns/timeFormat'
import { pluralize } from '../../../patterns/pluralize'
import { copyText } from '../../../patterns/useCopy'
import { AnswerChart } from '../AnswerChart'
import { downloadText } from '../AnswerDataTable'
import { tableCsv, tableTsv, type AnswerTable } from '../answerTables'
import { unique } from '../textTables'
import type { AnswerChartSpec } from '../chartSpec'
import { viewKeyOf } from './fence'
import {
  parseView,
  type ActionsBlock,
  type Basis,
  type ChartBlock,
  type ChecklistBlock,
  type CompareBlock,
  type ControlBlock,
  type ListBlock,
  type MetricsBlock,
  type ProgressBlock,
  type ScheduleBlock,
  type SectionBlock,
  type TableBlock,
  type TabsBlock,
  type TimelineBlock,
  type View,
  type ViewAction,
  type ViewBlock,
  type ViewCell,
  type ViewRow,
  type ViewTone,
} from './schema'
import { withViewContext } from './viewContext'
import { useViewHost, type ViewHost } from './viewContextProvider'
import {
  ALL,
  activeFilters,
  comparePicked,
  describeView,
  fillPrompt,
  filterRows,
  dayText,
  hasUnfilled,
  optionKey,
  scheduleDefault,
  tabValue,
  valueOf,
} from './viewModel'
import {
  currentValues,
  markViewContextSent,
  referToRow,
  type ViewValue,
  type ViewValues,
  useViewValues,
} from './viewState'

interface Ctx {
  view: View
  values: ViewValues
  set: (key: string, value: ViewValue) => void
  host: ViewHost | null
  now: Date
  ask: ((text: string, omit?: string) => void) | undefined
  refer: ((row: { title: string; state: string }) => void) | undefined
  expanded: boolean
}

function ExpandButton({
  title,
  ctx,
  render,
}: {
  title: string
  ctx: Ctx
  render: (inner: Ctx) => ReactNode
}) {
  const [open, setOpen] = useState(false)
  if (ctx.expanded) return null
  const close = () => setOpen(false)
  const inner: Ctx = {
    ...ctx,
    expanded: true,
    ask: ctx.ask
      ? (text) => {
          close()
          ctx.ask?.(text)
        }
      : undefined,
    refer: ctx.refer
      ? (row) => {
          close()
          ctx.refer?.(row)
        }
      : undefined,
  }
  return (
    <>
      <Tooltip tooltip="Expand" placement="top" triggerAsChild>
        <Button
          variant="invisible"
          size="icon-xs"
          aria-label={`Expand ${title}`}
          onClick={() => setOpen(true)}
        >
          <Maximize2 aria-hidden />
        </Button>
      </Tooltip>
      <DialogShell open={open} size="wide" title={title} onDismiss={close} actions={null}>
        {open && <ChatView label={title}>{render(inner)}</ChatView>}
      </DialogShell>
    </>
  )
}

const BASIS_WORDS: Record<Basis, string | null> = {
  actual: null,
  calculated: 'Calculated',
  estimate: 'Estimate',
  unavailable: 'Not available',
}

const BADGE_TONE: Record<
  ViewTone,
  'success-subtle' | 'warning-subtle' | 'destructive-subtle' | 'neutral-subtle' | 'info-subtle'
> = {
  good: 'success-subtle',
  warning: 'warning-subtle',
  bad: 'destructive-subtle',
  neutral: 'neutral-subtle',
  info: 'info-subtle',
}

const STATUS_WORDS: [RegExp, ViewTone][] = [
  [/\b(healthy|on track|done|complete(d)?|paid|active|won|passed|ok)\b/i, 'good'],
  [/\b(at risk|warning|pending|late|overdue|stale|waiting)\b/i, 'warning'],
  [/\b(failed|off track|churned|lost|blocked|error|critical)\b/i, 'bad'],
]

const statusTone = (
  value: string,
  tones: Readonly<Record<string, ViewTone>> | undefined,
): ViewTone =>
  tones?.[value] ?? STATUS_WORDS.find(([pattern]) => pattern.test(value))?.[1] ?? 'neutral'

const cellText = (value: ViewCell | undefined, numeric = false): string => {
  if (value === null || value === undefined) return ''
  if (typeof value === 'number') return numeric ? formatNumber(value, { digits: 2 }) : String(value)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return value
}

const isNumberColumn = (rows: readonly ViewRow[], key: string) =>
  rows.some((row) => typeof row[key] === 'number') &&
  rows.every((row) => row[key] === null || row[key] === undefined || typeof row[key] === 'number')

const basisMeta = (basis: Basis | undefined) => (basis ? BASIS_WORDS[basis] : null)

const joinMeta = (...parts: (string | null | undefined | false)[]) =>
  parts.filter((part): part is string => Boolean(part)).join(' · ') || undefined

function ActionButton({ action, ctx }: { action: ViewAction; ctx: Ctx }) {
  const variant = 'secondary'
  if (action.kind === 'open') {
    const external = /^https:/i.test(action.href)
    return (
      <Button asChild variant={variant} size="small">
        <AppLink href={action.href} external={external}>
          {action.label}
          {external && <ExternalLink aria-hidden />}
        </AppLink>
      </Button>
    )
  }
  if (action.kind === 'copy')
    return (
      <Button
        variant={variant}
        size="small"
        onClick={() => void copyText(action.text, { copied: 'Copied' })}
      >
        <Copy aria-hidden />
        {action.label}
      </Button>
    )
  const prompt = fillPrompt(action.prompt, ctx.view, ctx.values, {}, ctx.now)
  const ask = ctx.ask
  const reason = !ask
    ? 'Open this chat to continue'
    : ctx.host?.askBlockedReason
      ? ctx.host.askBlockedReason
      : hasUnfilled(prompt)
        ? 'Pick an option first'
        : undefined
  const sent =
    sentPrompts(ctx.values).includes(prompt) || repliesOf(ctx.host).includes(plain(prompt))
  return (
    <Tooltip
      tooltip={reason ?? (sent ? 'Sent' : `Sends: ${prompt}`)}
      placement="top"
      triggerAsChild
    >
      <Button
        variant={variant}
        size="small"
        disabledReason={reason ?? (sent ? 'Already sent' : undefined)}
        onClick={() => {
          ctx.set(SENT_KEY, [...sentPrompts(ctx.values), prompt])
          ask?.(prompt)
        }}
      >
        {sent && <Check aria-hidden />}
        {fillPrompt(action.label, ctx.view, ctx.values, {}, ctx.now)}
      </Button>
    </Tooltip>
  )
}

function ActionsRow({ block, ctx }: { block: ActionsBlock; ctx: Ctx }) {
  return (
    <ChatViewBar>
      {block.items.map((action, index) => (
        <ActionButton key={index} action={action} ctx={ctx} />
      ))}
    </ChatViewBar>
  )
}

const CHANGE_TONE = (
  trend: DeltaMovement | undefined,
  good: 'up' | 'down' | 'neutral' | undefined,
): DeltaTone => {
  if (!trend || trend === 'flat' || !good || good === 'neutral') return 'neutral'
  return trend === good ? 'good' : 'bad'
}

function Metrics({ block }: { block: MetricsBlock }) {
  return (
    <ChatMetrics
      label={block.title ?? 'Key numbers'}

      items={block.items.map((item, index) => ({
        key: `${index}`,
        label: item.label,
        value:
          typeof item.value === 'number'
            ? formatNumber(item.value, {
                compact: Math.abs(item.value) >= 100_000,
                digits: Math.abs(item.value) >= 100_000 ? 2 : 1,
              })
            : item.value,
        unit: item.unit,
        basis:
          item.basis === 'estimate' || item.basis === 'unavailable'
            ? (basisMeta(item.basis) ?? undefined)
            : undefined,
        change: item.change ? (
          <DeltaChip
            movement={item.trend ?? 'flat'}
            tone={CHANGE_TONE(item.trend, item.good)}
            text={item.change}
          />
        ) : undefined,
        note: item.note,
      }))}
    />
  )
}

interface Frame {
  toolbar?: ReactNode
  switcher?: ReactNode
  expand?: ReactNode
}

const colorSlots = (block: ChartBlock): Record<string, number> => {
  const names = block.split
    ? [
        ...new Set(
          block.data.flatMap((row) => {
            const value = row[block.split ?? '']
            return value === null || value === undefined ? [] : [String(value)]
          }),
        ),
      ]
    : block.series
  return Object.fromEntries(names.map((name, index) => [name, index]))
}

function Chart({ block, ctx, frame }: { block: ChartBlock; ctx: Ctx; frame?: Frame }) {
  const keys = useMemo(() => new Set(block.data.flatMap((row) => Object.keys(row))), [block.data])
  const filters = useMemo(
    () => activeFilters(ctx.view, ctx.values, block.filters, keys),
    [ctx.view, ctx.values, block.filters, keys],
  )
  const spec = useMemo<AnswerChartSpec | null>(() => {
    const rows = filterRows(block.data, (row) => row, filters)
    const amountOf = (value: ViewCell | undefined): number | null => {
      if (typeof value === 'number') return Number.isFinite(value) ? value : null
      if (typeof value !== 'string' || value.trim() === '') return null
      const parsed = Number(value)
      return Number.isFinite(parsed) ? parsed : null
    }
    const labelOf = (value: ViewCell | undefined) =>
      value === null || value === undefined || typeof value === 'boolean' ? null : value
    let series = block.kind === 'pie' ? block.series.slice(0, 1) : block.series
    let data: Record<string, string | number>[]
    if (block.split && block.kind !== 'pie') {
      const measure = block.series[0] ?? ''
      const order: string[] = []
      const groups: string[] = []
      const wide = new Map<string, Record<string, string | number>>()
      for (const row of rows) {
        const label = labelOf(row[block.x])
        const group = labelOf(row[block.split])
        if (label === null || group === null) continue
        const name = String(group)
        if (!groups.includes(name)) groups.push(name)
        const key = String(label)
        if (!wide.has(key)) {
          order.push(key)
          wide.set(key, { [block.x]: label })
        }
        const entry = wide.get(key)
        const amount = amountOf(row[measure])
        if (entry && amount !== null)
          entry[name] = (typeof entry[name] === 'number' ? entry[name] : 0) + amount
      }
      series = groups.slice(0, 8)
      data = order.flatMap((key) => {
        const entry = wide.get(key)
        return entry ? [entry] : []
      })
      const long = rows.flatMap((row) => {
        const label = labelOf(row[block.x])
        const group = labelOf(row[block.split ?? ''])
        return label === null || group === null
          ? []
          : [
              {
                [block.x]: label,
                [block.split ?? '']: group,
                [measure]: amountOf(row[measure]) ?? '',
              },
            ]
      })
      if (data.length === 0 || series.length === 0) return null
      return {
        kind: block.kind,
        title: block.title ?? '',
        xKey: block.x,
        series,
        data,
        rows: long,
        columns: [block.x, block.split, measure],
        unit: block.unit ?? null,
        colors: colorSlots(block),
      }
    } else {
      data = rows.flatMap((row) => {
        const label = labelOf(row[block.x])
        if (label === null) return []
        const entry: Record<string, string | number> = { [block.x]: label }
        for (const name of series) {
          const amount = amountOf(row[name])
          if (amount !== null) entry[name] = amount
        }
        return [entry]
      })
    }
    if (data.length === 0 || series.length === 0) return null
    return {
      kind: block.kind,
      title: block.title ?? '',
      xKey: block.x,
      series,
      data,
      rows: data,
      columns: [block.x, ...series],
      unit: block.unit ?? null,
      colors: colorSlots(block),
    }
  }, [block, filters])
  if (!spec)
    return (
      <>
        {frame && <ChatViewBar end={frame.switcher}>{frame.toolbar}</ChatViewBar>}
        <ChatViewEmpty>Nothing to chart for this filter.</ChatViewEmpty>
      </>
    )
  const title = block.title ?? ctx.view.title ?? 'Chart'
  return (
    <AnswerChart
      spec={spec}
      meta={basisMeta(block.basis)}
      height={ctx.expanded ? 420 : undefined}
      expandable={false}
      toolbar={frame?.toolbar}
      switcher={
        <>
          {frame?.switcher}
          {frame ? (
            frame.expand
          ) : (
            <ExpandButton
              title={title}
              ctx={ctx}
              render={(inner) => <Chart block={block} ctx={inner} />}
            />
          )}
        </>
      }
    />
  )
}

const PAGE = 25

const NO_SORT = '__listed__'

const SEVERITY: Record<ViewTone, number> = { bad: 0, warning: 1, info: 2, neutral: 3, good: 4 }

const shownText = (column: TableBlock['columns'][number], value: ViewCell | undefined) =>
  column.kind === 'date' && typeof value === 'string' && ISO_DAY.test(value)
    ? formatAbsolute(value.slice(0, 10), { dateOnly: true })
    : typeof value === 'number'
      ? formatNumber(value, { digits: 2 })
      : cellText(value)

const rowName = (block: TableBlock, row: ViewRow) => {
  const [first, second] = block.columns
  const name = first ? shownText(first, row[first.key]) : ''
  const extra = second && second.kind !== 'number' ? shownText(second, row[second.key]) : ''
  return extra ? `${name}, ${extra}` : name
}

const rowReference = (block: TableBlock, row: ViewRow) => {
  const [, ...rest] = block.columns
  const facts = rest
    .slice(0, 5)
    .flatMap((column) => {
      const text = shownText(column, row[column.key])
      return text ? [`${column.label ?? column.key}: ${text}`] : []
    })
    .join(', ')
  const name = block.columns[0] ? shownText(block.columns[0], row[block.columns[0].key]) : ''
  return { title: block.title ? `${name} in ${block.title}` : name, state: facts || name }
}

const exportName = (title: string | undefined) =>
  (title ?? 'agnes-table')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '') || 'agnes-table'

const SENT_KEY = '__sent'

const REPLY_SEP = '\u0000'

const plain = (text: string) => text.replace(/\s+/g, ' ').trim()

const repliesOf = (host: ViewHost | null): string[] =>
  host?.replied ? host.replied.split(REPLY_SEP).map(plain) : []

const sentPrompts = (values: ViewValues): readonly string[] => {
  const sent = values[SENT_KEY]
  return Array.isArray(sent) ? sent : []
}

const ISO_DAY = /^\d{4}-\d{2}-\d{2}($|T)/

function TableView({ block, ctx, frame }: { block: TableBlock; ctx: Ctx; frame?: Frame }) {
  const [sort, setSort] = useState<ChatViewSort | null>(block.sort ?? null)
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const keys = useMemo(
    () =>
      new Set([
        ...block.columns.map((column) => column.key),
        ...block.rows.flatMap((row) => Object.keys(row)),
      ]),
    [block.columns, block.rows],
  )
  const numeric = useMemo(
    () =>
      block.columns.map(
        (column) =>
          column.kind === 'number' ||
          (column.kind === undefined && isNumberColumn(block.rows, column.key)),
      ),
    [block.columns, block.rows],
  )
  const filters = useMemo(
    () => activeFilters(ctx.view, ctx.values, block.filters, keys),
    [ctx.view, ctx.values, block.filters, keys],
  )
  const empty = block.rows.length === 0
  const searchable = !empty && (block.search ?? block.rows.length > 12)
  const rows = useMemo(() => {
    const narrowed = filterRows(block.rows, (row) => row, filters)
    const needle = query.trim().toLowerCase()
    const searched = needle
      ? narrowed.filter((row) =>
          block.columns.some((column) => cellText(row[column.key]).toLowerCase().includes(needle)),
        )
      : narrowed
    if (!sort) return searched
    const at = block.columns.findIndex((column) => column.key === sort.key)
    const isNum = numeric[at] ?? false
    const column = block.columns[at]
    const rank = (value: ViewCell | undefined) =>
      SEVERITY[statusTone(cellText(value), column?.tones)]
    return [...searched].sort((a, b) => {
      const left = a[sort.key]
      const right = b[sort.key]
      const order =
        column?.kind === 'status'
          ? rank(left) - rank(right)
          : isNum
            ? (typeof left === 'number' ? left : -Infinity) -
              (typeof right === 'number' ? right : -Infinity)
            : cellText(left).localeCompare(cellText(right), undefined, { numeric: true })
      return sort.dir === 'asc' ? order : -order
    })
  }, [block.rows, block.columns, filters, query, sort, numeric])
  const size = ctx.expanded ? Math.max(block.pageSize ?? PAGE, 50) : (block.pageSize ?? PAGE)
  const pages = Math.max(1, Math.ceil(rows.length / size))
  const current = Math.min(page, pages - 1)
  const shown = rows.slice(current * size, current * size + size)
  const narrowed = rows.length !== block.rows.length
  const exportOf = (): AnswerTable => {
    const labels = unique(block.columns.map((column) => column.label ?? column.key))
    return {
      key: 'view',
      columns: labels,
      rows: rows.map((row) =>
        Object.fromEntries(
          block.columns.map((column, at) => [labels[at] ?? column.key, cellText(row[column.key])]),
        ),
      ),
      truncated: false,
    }
  }
  return (
    <ChatViewTable
      label={block.title ?? 'Table'}
      caption={
        <ChatCaption
          icon={<Table2 />}
          title={block.title}
          meta={joinMeta(
            narrowed
              ? `${rows.length} of ${pluralize(block.rows.length, 'row', 'rows')}`
              : pluralize(block.rows.length, 'row', 'rows'),
            basisMeta(block.basis),
          )}
          actions={
            <>
              {frame?.switcher}
              {empty ? null : frame ? (
                frame.expand
              ) : (
                <ExpandButton
                  title={block.title ?? ctx.view.title ?? 'Table'}
                  ctx={ctx}
                  render={(inner) => <TableView block={block} ctx={inner} />}
                />
              )}
              {!empty && (
                <>
                  <Tooltip tooltip="Copy rows" placement="top" triggerAsChild>
                    <Button
                      variant="invisible"
                      size="icon-xs"
                      aria-label="Copy rows"
                      onClick={() =>
                        void copyText(tableTsv(exportOf()), {
                          copied: 'Rows copied. They paste as columns in Sheets and Excel.',
                        })
                      }
                    >
                      <Copy aria-hidden />
                    </Button>
                  </Tooltip>
                  <Tooltip tooltip="Download CSV" placement="top" triggerAsChild>
                    <Button
                      variant="invisible"
                      size="icon-xs"
                      aria-label="Download CSV"
                      onClick={() =>
                        downloadText(
                          `${exportName(block.title ?? ctx.view.title)}.csv`,
                          tableCsv(exportOf()),
                        )
                      }
                    >
                      <Download aria-hidden />
                    </Button>
                  </Tooltip>
                </>
              )}
            </>
          }
        />
      }
      toolbar={
        searchable || frame?.toolbar ? (
          <>
            {frame?.toolbar}
            {searchable && (
              <SearchInput
                type="search"
                aria-label={`Search ${block.title ?? 'the table'}`}
                placeholder="Search rows"
                value={query}
                disableDebounce
                onValueChange={(next: string) => {
                  setQuery(next)
                  setPage(0)
                }}
              />
            )}
          </>
        ) : undefined
      }
      columns={block.columns.map((column, at) => ({
        key: column.key,
        label: column.label ?? column.key,
        numeric: numeric[at],
        nowrap: numeric[at] || column.kind === 'date' || column.kind === 'status',
      }))}
      rows={shown.map((row, index) => ({
        key: `${current}-${index}`,
        cells: block.columns.map((column, at) => {
          const value = row[column.key]
          return column.kind === 'status' && typeof value === 'string' && value ? (
            <Badge variant="pill" color={BADGE_TONE[statusTone(value, column.tones)]}>
              {value}
            </Badge>
          ) : column.kind === 'date' && typeof value === 'string' && ISO_DAY.test(value) ? (
            formatAbsolute(value.slice(0, 10), { dateOnly: true })
          ) : (
            cellText(value, numeric[at])
          )
        }),
        action: ctx.refer ? (
          <Tooltip tooltip="Ask about this row" placement="top" triggerAsChild>
            <Button
              variant="invisible"
              size="icon-xs"
              aria-label={`Ask about ${rowName(block, row)}`}
              onClick={() => ctx.refer?.(rowReference(block, row))}
            >
              <MessageSquare aria-hidden />
            </Button>
          </Tooltip>
        ) : undefined,
      }))}
      scroll={false}
      cardSort={
        block.rows.length < 2 ? undefined : (
          <ChatViewControl label="Sort by">
            <Select
              aria-label="Sort rows by"
              items={[
                { value: NO_SORT, label: 'As listed' },
                ...block.columns.map((column) => ({
                  value: column.key,
                  label: column.label ?? column.key,
                })),
              ]}
              value={sort?.key ?? NO_SORT}
              onValueChange={(next: string | null) => {
                setSort(!next || next === NO_SORT ? null : { key: next, dir: sort?.dir ?? 'asc' })
                setPage(0)
              }}
            />
            {sort && (
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label={sort.dir === 'asc' ? 'Sort descending' : 'Sort ascending'}
                onClick={() => setSort({ key: sort.key, dir: sort.dir === 'asc' ? 'desc' : 'asc' })}
              >
                {sort.dir === 'asc' ? <ArrowUp aria-hidden /> : <ArrowDown aria-hidden />}
              </Button>
            )}
          </ChatViewControl>
        )
      }
      sort={sort}
      onSort={(key) => {
        setSort((was) =>
          was?.key === key
            ? was.dir === 'asc'
              ? { key, dir: 'desc' }
              : null
            : { key, dir: 'asc' },
        )
        setPage(0)
      }}
      empty={
        <ChatViewEmpty
          action={
            query ? (
              <Button variant="invisible" size="small" onClick={() => setQuery('')}>
                Clear search
              </Button>
            ) : undefined
          }
        >
          {block.rows.length === 0 ? 'No rows to show.' : 'No rows match.'}
        </ChatViewEmpty>
      }
      footer={
        pages > 1 ? (
          <>
            <span>
              {current * size + 1}–{Math.min(rows.length, current * size + size)} of {rows.length}
            </span>
            <span className="tw:ml-auto tw:inline-flex tw:gap-1">
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label="Previous page"
                disabledReason={current === 0 ? 'First page' : undefined}
                onClick={() => setPage(current - 1)}
              >
                <ChevronLeft aria-hidden />
              </Button>
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label="Next page"
                disabledReason={current >= pages - 1 ? 'Last page' : undefined}
                onClick={() => setPage(current + 1)}
              >
                <ChevronRight aria-hidden />
              </Button>
            </span>
          </>
        ) : undefined
      }
    />
  )
}

const LIST_FOLD = 8

function ListView({ block, ctx }: { block: ListBlock; ctx: Ctx }) {
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const keys = useMemo(
    () => new Set(block.items.flatMap((item) => Object.keys(item.fields ?? {}))),
    [block.items],
  )
  const filters = useMemo(
    () => activeFilters(ctx.view, ctx.values, block.filters, keys),
    [ctx.view, ctx.values, block.filters, keys],
  )
  const rowOf = (item: ListBlock['items'][number]): ViewRow => ({
    title: item.title,
    subtitle: item.subtitle ?? null,
    meta: item.meta ?? null,
    ...item.fields,
  })
  const needle = query.trim().toLowerCase()
  const matched = filterRows(block.items, rowOf, filters).filter(
    (item) =>
      !needle ||
      Object.values(rowOf(item)).some((value) => cellText(value).toLowerCase().includes(needle)),
  )
  const shown = all ? matched : matched.slice(0, LIST_FOLD)
  const searchable = block.search ?? block.items.length > LIST_FOLD
  const title = block.title ?? 'Items'
  return (
    <>
      {searchable && (
        <ChatViewBar>
          <SearchInput
            type="search"
            aria-label={`Search ${title}`}
            placeholder={`Search ${title.toLowerCase()}`}
            value={query}
            disableDebounce
            onValueChange={(next: string) => setQuery(next)}
          />
        </ChatViewBar>
      )}
      {matched.length === 0 ? (
        <ChatViewEmpty
          action={
            query ? (
              <Button variant="invisible" size="small" onClick={() => setQuery('')}>
                Clear search
              </Button>
            ) : undefined
          }
        >
          {block.items.length === 0 ? 'Nothing here yet.' : 'Nothing matches.'}
        </ChatViewEmpty>
      ) : (
        <ChatThingList
          label={title}
          caption={
            <ChatCaption
              icon={<List />}
              title={title}
              meta={
                matched.length !== block.items.length
                  ? `${matched.length} of ${block.items.length}`
                  : pluralize(block.items.length, 'item', 'items')
              }
            />
          }
          items={shown.map((item, index) => ({
            key: `${index}-${item.title}`,
            kind: <CircleDot />,
            name: item.href ? (
              <AppLink href={item.href} external={/^https:/i.test(item.href)}>
                {item.title}
              </AppLink>
            ) : (
              item.title
            ),
            meta: joinMeta(item.meta, item.subtitle),
            actions: item.status ? (
              <Badge variant="pill" color={BADGE_TONE[item.status.tone]}>
                {item.status.label}
              </Badge>
            ) : undefined,
          }))}
          footer={
            matched.length > LIST_FOLD ? (
              <Button variant="invisible" size="small" onClick={() => setAll((was) => !was)}>
                {all ? 'Show fewer' : `Show all ${matched.length}`}
              </Button>
            ) : undefined
          }
        />
      )}
    </>
  )
}

function Checklist({ block, ctx }: { block: ChecklistBlock; ctx: Ctx }) {
  const value = valueOf(block, ctx.values, ctx.now)
  const done = new Set(Array.isArray(value) ? value : [])
  const count = block.items.filter((item) => done.has(item.id)).length
  return (
    <ChatChecklist
      label={block.title ?? 'Checklist'}
      caption={
        <ChatCaption
          icon={<ListChecks />}
          title={block.title ?? 'Checklist'}
          meta={`${count} of ${block.items.length} done · ticks stay on this device`}
        />
      }
      items={block.items.map((item) => ({
        id: item.id,
        label: item.label,
        detail: item.detail,
        meta: item.meta,
        done: done.has(item.id),
      }))}
      onToggle={(id, on) => {
        const next = new Set(done)
        if (on) next.add(id)
        else next.delete(id)
        ctx.set(
          block.id,
          block.items.filter((item) => next.has(item.id)).map((item) => item.id),
        )
      }}
    />
  )
}

const TIMELINE_WORDS: Record<ChatTimelineState, string> = {
  done: 'done',
  current: 'in progress',
  upcoming: 'upcoming',
  failed: 'failed',
  skipped: 'skipped',
}

function Timeline({ block }: { block: TimelineBlock }) {
  return (
    <ChatTimeline
      label={block.title ?? 'Timeline'}
      caption={block.title ? <ChatCaption icon={<History />} title={block.title} /> : undefined}
      items={block.items.map((item, index) => {
        const state = item.status ?? 'upcoming'
        return {
          key: `${index}`,
          when: item.when,
          title: item.title,
          detail: item.detail,
          state,
          stateText: item.status ? TIMELINE_WORDS[state] : undefined,
        }
      })}
    />
  )
}

const PROGRESS: Record<
  NonNullable<ProgressBlock['items'][number]['status']>,
  {
    tone: ChatProgressTone
    word: string
    badge: 'success-subtle' | 'warning-subtle' | 'destructive-subtle' | 'neutral-subtle'
  }
> = {
  on_track: { tone: 'success', word: 'On track', badge: 'success-subtle' },
  at_risk: { tone: 'warning', word: 'At risk', badge: 'warning-subtle' },
  off_track: { tone: 'error', word: 'Off track', badge: 'destructive-subtle' },
  done: { tone: 'default', word: 'Done', badge: 'neutral-subtle' },
}

function ProgressView({ block }: { block: ProgressBlock }) {
  return (
    <ChatProgressList
      label={block.title ?? 'Progress'}
      caption={<ChatCaption icon={<Gauge />} title={block.title ?? 'Progress'} />}
      items={block.items.map((item, index) => {
        const percent = item.total ? (item.value / item.total) * 100 : item.value
        const status = item.status ? PROGRESS[item.status] : null
        return {
          key: `${index}`,
          label: item.label,
          percent,
          shown: item.total
            ? `${formatNumber(item.value)} of ${formatNumber(item.total)}`
            : `${formatNumber(item.value, { digits: 0 })}%`,
          tone: status?.tone ?? 'default',
          status: status ? (
            <Badge variant="pill" color={status.badge}>
              {status.word}
            </Badge>
          ) : undefined,
          note: item.note,
        }
      })}
    />
  )
}

function Compare({ block, ctx }: { block: CompareBlock; ctx: Ctx }) {
  const choose = block.choose
  const replies = repliesOf(ctx.host)
  const replied = choose
    ? replies
        .map((reply) =>
          block.options.find(
            (option) =>
              plain(
                fillPrompt(choose.prompt, ctx.view, ctx.values, { choice: option.name }, ctx.now),
              ) === reply,
          ),
        )
        .filter((option) => option !== undefined)
        .at(-1)
    : undefined
  const picked = replied?.id ?? comparePicked(block, valueOf(block, ctx.values, ctx.now))
  const ask = ctx.ask
  const criteria = block.criteria ?? []
  return (
    <ChatCompare
      label={block.title ?? 'Comparison'}
      caption={block.title ? <ChatCaption icon={<Columns3 />} title={block.title} /> : undefined}
      criteria={criteria.map((criterion) => criterion.label)}
      options={block.options.map((option) => ({
        id: option.id,
        name: option.name,
        plainName: option.name,
        summary: option.summary,
        recommended: option.recommended,
        values: criteria.map((criterion) => {
          const value = option.values?.[criterion.key]
          return value === undefined || value === null || value === ''
            ? undefined
            : cellText(value, typeof value === 'number')
        }),
        pros: option.pros ?? [],
        cons: option.cons ?? [],
      }))}
      selected={picked}
      onSelect={
        choose
          ? (id) => {
              const option = block.options.find((entry) => entry.id === id)
              if (!option || !ask || ctx.host?.askBlockedReason) {
                ctx.set(block.id, id)
                return
              }
              const text = fillPrompt(
                choose.prompt,
                ctx.view,
                ctx.values,
                { choice: option.name },
                ctx.now,
              )
              ctx.set(block.id, id)
              ctx.set(SENT_KEY, [...sentPrompts(ctx.values), text])
              ask(text, block.id)
            }
          : undefined
      }
      pickLabel={choose ? 'Choose' : 'Pick'}
    />
  )
}

const isoToday = (now: Date) =>
  `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`

function Schedule({ block, ctx }: { block: ScheduleBlock; ctx: Ctx }) {
  const days = [...block.days].sort((a, b) => a.date.localeCompare(b.date))
  const value = valueOf(block, ctx.values, ctx.now)
  const selected =
    typeof value === 'string' && days.some((day) => day.date === value)
      ? value
      : scheduleDefault(block, ctx.now)
  const today = isoToday(ctx.now)
  const day = days.find((entry) => entry.date === selected)
  return (
    <ChatSchedule
      label={block.title ?? 'Schedule'}
      caption={
        block.title ? <ChatCaption icon={<CalendarDays />} title={block.title} /> : undefined
      }
      days={days.map((entry) => ({
        key: entry.date,
        weekday: dayText(entry.date, 'weekday'),
        day: dayText(entry.date, 'day'),
        full: entry.label
          ? `${entry.label}, ${dayText(entry.date, 'full')}`
          : dayText(entry.date, 'full'),
        count: entry.items.length,
        today: entry.date === today,
      }))}
      selected={selected}
      onSelect={(key) => ctx.set(block.id, key)}
      entries={(day?.items ?? []).map((item, index) => ({
        key: `${index}`,
        time: item.time,
        title: item.title,
        detail: item.detail,
        tag: item.tag,
        tagTone:
          item.tag && /deadline|due|urgent/i.test(item.tag) ? ('warning' as const) : undefined,
      }))}
      empty="Nothing planned for this day."
    />
  )
}

function Control({ block, ctx }: { block: ControlBlock; ctx: Ctx }) {
  return (
    <ChatViewControl label={block.kind === 'search' ? undefined : block.label}>
      <ControlInput block={block} ctx={ctx} />
    </ChatViewControl>
  )
}

function ControlInput({ block, ctx }: { block: ControlBlock; ctx: Ctx }) {
  const value = valueOf(block, ctx.values, ctx.now)
  if (block.kind === 'search')
    return (
      <SearchInput
        type="search"
        aria-label={block.label}
        placeholder={block.label}
        value={typeof value === 'string' ? value : ''}
        disableDebounce
        onValueChange={(next: string) => ctx.set(block.id, next)}
      />
    )
  const options = block.options ?? []
  if (block.kind === 'segmented' && options.length <= 6)
    return (
      <Segmented
        type="single"
        size="small"
        aria-label={block.label}
        value={typeof value === 'string' ? value : ''}
        onValueChange={(next: string) => {
          if (next) ctx.set(block.id, next)
        }}
      >
        {options.map((option) => (
          <Segmented.Item key={optionKey(option.value)} value={optionKey(option.value)}>
            {option.label}
          </Segmented.Item>
        ))}
      </Segmented>
    )
  return (
    <Select
      aria-label={block.label}
      items={[
        ...(options.some((option) => option.value === null)
          ? []
          : [{ value: ALL, label: `Any ${block.label.toLowerCase()}` }]),
        ...options.map((option) => ({ value: optionKey(option.value), label: option.label })),
      ]}
      value={
        typeof value === 'string' && value !== ALL
          ? value
          : options.some((option) => option.value === null)
            ? optionKey(null)
            : ALL
      }
      onValueChange={(next: string | null) => {
        if (next) ctx.set(block.id, next)
      }}
    />
  )
}

function TabsView({ block, ctx }: { block: TabsBlock; ctx: Ctx }) {
  const value = tabValue(block, valueOf(block, ctx.values, ctx.now))
  const triggers = block.tabs.map((tab, index) => ({ value: String(index), title: tab.label }))
  return (
    <Tabs
      triggers={triggers}
      value={value}
      onValueChange={(next: string) => ctx.set(block.id, next)}
      aria-label="View sections"
    >
      {block.tabs.map((tab, index) => (
        <TabsContent key={index} value={String(index)}>
          <Blocks blocks={tab.blocks} ctx={ctx} />
        </TabsContent>
      ))}
    </Tabs>
  )
}

function Section({ block, ctx }: { block: SectionBlock; ctx: Ctx }) {
  const [open, setOpen] = useState(block.open ?? false)
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <Collapsible.Trigger asChild>
        <Button variant="invisible" size="small" aria-expanded={open} className="tw:self-start">
          <ChevronRight aria-hidden className={open ? 'tw:rotate-90' : undefined} />
          {block.title}
          {block.summary && !open && (
            <span className="tw:text-muted-foreground">· {block.summary}</span>
          )}
        </Button>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:flex tw:flex-col tw:gap-3 tw:pt-2">
          <Blocks blocks={block.blocks} ctx={ctx} />
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}

const NOTE_TONE = { info: 'neutral', warning: 'warn', estimate: 'neutral' } as const

function One({ block, ctx }: { block: ViewBlock; ctx: Ctx }): ReactNode {
  switch (block.type) {
    case 'text':
      return (
        <Markdown.Block diagramActions={diagramFullScreenOn() ? diagramViewerAction : undefined}>
          {block.text}
        </Markdown.Block>
      )
    case 'metrics':
      return <Metrics block={block} />
    case 'chart':
      return <Chart block={block} ctx={ctx} />
    case 'table':
      return <TableView block={block} ctx={ctx} />
    case 'list':
      return <ListView block={block} ctx={ctx} />
    case 'checklist':
      return <Checklist block={block} ctx={ctx} />
    case 'timeline':
      return <Timeline block={block} />
    case 'steps':
      return (
        <ChatFlowSteps
          label={block.title ?? 'Steps'}
          caption={
            block.title ? <ChatCaption icon={<ListOrdered />} title={block.title} /> : undefined
          }
          current={block.current}
          items={block.items.map((item, index) => ({
            key: `${index}`,
            title: item.title,
            detail: item.detail,
          }))}
        />
      )
    case 'progress':
      return <ProgressView block={block} />
    case 'compare':
      return <Compare block={block} ctx={ctx} />
    case 'schedule':
      return <Schedule block={block} ctx={ctx} />
    case 'note':
      return block.tone === 'warning' ? (
        <Note tone={NOTE_TONE.warning}>{block.text}</Note>
      ) : (
        <ChatViewNote>{block.text}</ChatViewNote>
      )
    case 'actions':
      return <ActionsRow block={block} ctx={ctx} />
    case 'tabs':
      return <TabsView block={block} ctx={ctx} />
    case 'section':
      return <Section block={block} ctx={ctx} />
    case 'control':
      return <Control block={block} ctx={ctx} />
  }
}

const isData = (block: ViewBlock | undefined): block is ChartBlock | TableBlock =>
  block?.type === 'chart' || block?.type === 'table'

const isDataTabs = (block: ViewBlock | undefined): block is TabsBlock =>
  block?.type === 'tabs' &&
  block.tabs.every((tab) => tab.blocks.length === 1 && isData(tab.blocks[0]))

function DataBlock({
  block,
  ctx,
  frame,
}: {
  block: ChartBlock | TableBlock
  ctx: Ctx
  frame?: Frame
}) {
  return block.type === 'chart' ? (
    <Chart block={block} ctx={ctx} frame={frame} />
  ) : (
    <TableView block={block} ctx={ctx} frame={frame} />
  )
}

function DataSwitch({ block, toolbar, ctx }: { block: TabsBlock; toolbar?: ReactNode; ctx: Ctx }) {
  const stored = tabValue(block, valueOf(block, ctx.values, ctx.now))
  const [local, setLocal] = useState(stored)
  const value = ctx.expanded ? local : stored
  const shown = block.tabs[Number(value)]?.blocks[0]
  const switcher = (
    <Segmented
      type="single"
      size="small"
      aria-label="Show as"
      value={value}
      onValueChange={(next: string) => {
        if (!next) return
        if (ctx.expanded) setLocal(next)
        else ctx.set(block.id, next)
      }}
    >
      {block.tabs.map((tab, index) => {
        const kind = tab.blocks[0]?.type
        return (
          <Segmented.Item key={index} value={String(index)} aria-label={tab.label}>
            <Tooltip tooltip={tab.label} placement="top" triggerAsChild>
              <span className="tw:inline-flex">
                {kind === 'table' ? <Table2 aria-hidden /> : <ChartColumn aria-hidden />}
              </span>
            </Tooltip>
          </Segmented.Item>
        )
      })}
    </Segmented>
  )
  const expand = (
    <ExpandButton
      title={ctx.view.title ?? block.tabs[0]?.label ?? 'View'}
      ctx={ctx}
      render={(inner) => <DataSwitch block={block} toolbar={toolbar} ctx={inner} />}
    />
  )
  return isData(shown) ? (
    <DataBlock block={shown} ctx={ctx} frame={{ toolbar, switcher, expand }} />
  ) : null
}

const controlsFor = (list: readonly ControlBlock[], ctx: Ctx): ReactNode =>
  list.length > 0 ? (
    <>
      {list.map((control) => (
        <Control key={control.id} block={control} ctx={ctx} />
      ))}
    </>
  ) : undefined

function Blocks({ blocks, ctx }: { blocks: readonly ViewBlock[]; ctx: Ctx }) {
  const out: ReactNode[] = []
  let controls: ControlBlock[] = []
  const controlsNode = (list: ControlBlock[]) =>
    list.length > 0 ? (
      <>
        {list.map((control) => (
          <Control key={control.id} block={control} ctx={ctx} />
        ))}
      </>
    ) : undefined
  blocks.forEach((block, index) => {
    if (block.type === 'control') {
      controls.push(block)
      return
    }
    const toolbar = controlsNode(controls)
    if (isDataTabs(block)) {
      out.push(<DataSwitch key={index} block={block} toolbar={toolbar} ctx={ctx} />)
    } else if (isData(block) && controls.length > 0) {
      const attached = controls
      const expand = (
        <ExpandButton
          title={block.title ?? ctx.view.title ?? 'View'}
          ctx={ctx}
          render={(inner) => (
            <DataBlock
              block={block}
              ctx={inner}
              frame={{ toolbar: controlsFor(attached, inner) }}
            />
          )}
        />
      )
      out.push(<DataBlock key={index} block={block} ctx={ctx} frame={{ toolbar, expand }} />)
    } else {
      if (toolbar) out.push(<ChatViewBar key={`bar-${index}`}>{toolbar}</ChatViewBar>)
      out.push(<Fragment key={index}>{<One block={block} ctx={ctx} />}</Fragment>)
    }
    controls = []
  })
  const rest = controlsNode(controls)
  if (rest) out.push(<ChatViewBar key="bar-end">{rest}</ChatViewBar>)
  return <>{out}</>
}

function Invalid({ source }: { source: string }) {
  return (
    <Note
      tone="neutral"
      details={{
        summary: 'Show the data Agnes sent',
        body: <Markdown.Block>{`\`\`\`json\n${source.slice(0, 4000)}\n\`\`\``}</Markdown.Block>,
      }}
    >
      This part of the answer couldn't be drawn.
    </Note>
  )
}

function ParsedView({ view, dropped, viewKey }: { view: View; dropped: number; viewKey: string }) {
  const host = useViewHost()
  const now = useMemo(() => new Date(), [])
  const describe = useMemo(
    () => (values: ViewValues) => describeView(view, values, now),
    [view, now],
  )
  const { values, set } = useViewValues(viewKey, {
    chatId: host?.chatId ?? null,
    title: view.title ?? 'the answer',
    persist: Boolean(host?.chatId),
    describe,
  })
  const onAsk = host?.onAsk
  const ask = onAsk
    ? (text: string, omit?: string) => {
        const latest = currentValues(viewKey)
        const state = describe(
          omit
            ? Object.fromEntries(Object.entries(latest).filter(([key]) => key !== omit))
            : latest,
        )
        if (!state.trim()) markViewContextSent(host?.chatId ?? null)
        onAsk(withViewContext(text, { title: view.title ?? 'the answer', state }))
      }
    : undefined
  const focusComposer = host?.onFocusComposer
  const refer = focusComposer
    ? (row: { title: string; state: string }) => {
        referToRow(host?.chatId ?? null, row)
        focusComposer()
      }
    : undefined
  const ctx: Ctx = { view, values, set, host, now, ask, refer, expanded: false }
  return (
    <ChatView
      label={view.title ?? 'Answer view'}
      title={view.title}
      note={
        dropped > 0
          ? `${pluralize(dropped, 'part', 'parts')} of this view couldn't be shown.`
          : undefined
      }
    >
      <Blocks blocks={view.blocks} ctx={ctx} />
    </ChatView>
  )
}

export const ChatViewBlock = memo(function ChatViewBlock({ source }: { source: string }) {
  const host = useViewHost()
  const parsed = useMemo(() => parseView(source), [source])
  const viewKey = `${host?.chatId ?? `unsaved-${host?.messageId ?? 'none'}`}.${viewKeyOf(source)}`
  if (!parsed) return <Invalid source={source} />
  return <ParsedView view={parsed.view} dropped={parsed.dropped} viewKey={viewKey} />
})

export function ChatViewPending() {
  return (
    <ChatViewFrame label="Drawing a view">
      <StateView state="loading" message="Drawing a view" />
    </ChatViewFrame>
  )
}
