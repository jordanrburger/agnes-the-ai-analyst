import { Badge, ButtonInline } from '@keboola/design'
import { Check, KeyRound, PenLine } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import { FilterTabs, IndexBody, type Column } from '../../patterns'
import { ownerLabel } from '../admin-agents/PendingBlock'
import {
  ageText,
  askedByOwner,
  askerName,
  audienceName,
  isStale,
  matchesFilter,
  peopleCount,
  requestChips,
  riskIcon,
  summaryText,
  waitingMs,
  type RequestFilter,
  type ShareRequest,
} from './requests'

export const STALE_CLASS = 'tw:font-semibold tw:text-warning'

const FILTERS: readonly { value: RequestFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'risk', label: 'Needs a closer look' },
  { value: 'everyone', label: 'Everyone' },
  { value: 'stale', label: 'Over 2 days' },
]

function Chips({ item }: { item: ShareRequest }) {
  const chips = requestChips(item.row, item.request)
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-1">
      {chips.risk.map((c) => {
        const icon = riskIcon(c)
        return (
          <span key={c} className="rv-tag">
            {icon === 'change' ? (
              <PenLine aria-hidden />
            ) : icon === 'acts' ? (
              <KeyRound aria-hidden />
            ) : null}
            {c}
          </span>
        )
      })}
      {chips.caution.map((c) => (
        <Badge key={c} variant="pill" color="amber-inverse">
          {c}
        </Badge>
      ))}
      {chips.fresh && (
        <Badge
          variant="pill"
          color={chips.fresh.none ? 'green-inverse' : 'blue-inverse'}
          prefix={chips.fresh.none ? <Check /> : undefined}
        >
          {chips.fresh.label}
        </Badge>
      )}
      {chips.neutral.map((c) => (
        <Badge key={c} variant="pill" color="gray-inverse">
          {c}
        </Badge>
      ))}
    </div>
  )
}

function AgentName({ item, onOpen }: { item: ShareRequest; onOpen: (item: ShareRequest) => void }) {
  const { row, request } = item
  return (
    <ButtonInline
      type="button"
      variant="custom"
      color="custom"
      className="rq-name tw:text-foreground tw:no-underline tw:max-w-full tw:cursor-pointer tw:text-left tw:font-semibold"
      title={row.name}
      aria-label={`Review “${row.name}” for ${audienceName(request)}`}
      onClick={() => onOpen(item)}
    >
      {row.name}
    </ButtonInline>
  )
}

function columns(now: number, onOpen: (item: ShareRequest) => void): Column<ShareRequest>[] {
  return [
    {
      id: 'who',
      header: 'Who would get it',

      col: { width: '22%' },
      cell: ({ request }) => {
        const people = peopleCount(request)
        return (
          <>
            <div className="tw:font-semibold">{audienceName(request)}</div>
            {people && (
              <div className="tw:truncate tw:text-sm tw:text-muted-foreground">{people}</div>
            )}
          </>
        )
      },
    },
    {
      id: 'agent',
      header: 'Agent',

      col: { width: '30%' },
      cell: (item) => {
        const { row, request } = item
        const sub = [
          ownerLabel(row),
          row.status === 'ready' ? 'Ready' : 'Draft',
          askedByOwner(row, request) ? '' : `Asked by ${askerName(row, request)}`,
        ].filter(Boolean)
        return (
          <div className="tw:min-w-0 tw:max-w-full">
            <AgentName item={item} onOpen={onOpen} />
            <div className="tw:truncate tw:text-sm tw:text-muted-foreground">{sub.join(' · ')}</div>
          </div>
        )
      },
    },
    {
      id: 'chips',
      header: 'Opens up',

      cell: (item) => <Chips item={item} />,
    },
    {
      id: 'age',
      header: 'Waiting',
      className: 'num stack-end',
      headClassName: 'num stack-end',
      col: { width: '96px' },
      cell: ({ request }) => {
        const ms = waitingMs(request, now)
        return <span className={isStale(ms) ? STALE_CLASS : undefined}>{ageText(ms)}</span>
      },
    },
  ]
}

/** The waiting requests as one row each: summary line, filters, and the rows
    (oldest first). A row opens the review; nothing is decided from the list. */
export function RequestList({
  items,
  openId,
  onOpen,
}: {
  items: ShareRequest[]
  openId: string | null
  onOpen: (item: ShareRequest) => void
}) {
  const [filter, setFilter] = useState<RequestFilter>('all')
  const now = Date.now()
  const counts = useMemo(
    () =>
      Object.fromEntries(
        FILTERS.map((f) => [f.value, items.filter((i) => matchesFilter(i, f.value, now)).length]),
      ) as Record<RequestFilter, number>,
    [items, now],
  )
  const visible = items.filter((i) => matchesFilter(i, filter, now))
  const tabs = FILTERS.map((f) => ({
    ...f,
    count: f.value === 'all' ? undefined : counts[f.value],
  }))
  return (
    <>
      <div className="tw:mb-3 tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0 tw:text-muted-foreground" data-testid="request-summary">
          {summaryText(items, now)}
        </p>
        <FilterTabs
          label="Filter requests"
          tabs={tabs}
          value={filter}
          onChange={(v) => setFilter(v as RequestFilter)}
        />
      </div>
      <IndexBody
        columns={columns(now, onOpen)}
        rows={visible}
        rowKey={(i) => i.request.request_id}
        state={visible.length === 0 ? 'nothing_found' : 'ready'}
        messages={{
          loading: '',
          empty: '',
          nothingFound: 'Nothing here. Clear the filter to see all requests.',
        }}
        tableExtraClassName="data-table--stack"
        selectedKey={openId}
        onRowActivate={onOpen}
      />
    </>
  )
}
