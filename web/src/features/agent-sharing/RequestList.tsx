import { ButtonInline } from '@keboola/design'
import { useMemo, useState } from 'react'
import {
  IndexSection,
  KindTile,
  StateView,
  type Column,
  type Facet,
  type FacetSelection,
  type IndexGroup,
} from '../../patterns'
import { ownerLabel } from '../admin-agents/PendingBlock'
import { RequestDisplay, useRequestDisplay } from './RequestDisplay'
import {
  ageText,
  audienceName,
  groupRequests,
  isStale,
  requestSearchText,
  peopleCount,
  sortRequests,
  summaryText,
  waitingMs,
  type ShareRequest,
} from './requests'
import { SEVERITIES, SEVERITY_LABEL } from './reviewModel'
import { SeverityPill } from './SeverityPill'

export const STALE_CLASS = 'tw:font-semibold tw:text-warning'

const WAITING_OVER = 'More than 2 days'
const EVERYONE = 'Everyone'
const A_GROUP = 'A group'

function requestFacets(now: number): Facet<ShareRequest>[] {
  return [
    {
      key: 'severity',
      label: 'Severity',
      options: SEVERITIES.map((s) => SEVERITY_LABEL[s]),
      order: SEVERITIES.map((s) => SEVERITY_LABEL[s]),
      values: ({ request }) => (request.severity ? [SEVERITY_LABEL[request.severity]] : []),
    },
    {
      key: 'who',
      label: 'Shared with',
      order: [EVERYONE, A_GROUP],
      values: ({ request }) => [request.is_everyone ? EVERYONE : A_GROUP],
    },
    { key: 'owner', label: 'Agent owner', values: ({ row }) => [ownerLabel(row)] },
    {
      key: 'waiting',
      label: 'Waiting time',
      values: ({ request }) => (isStale(waitingMs(request, now)) ? [WAITING_OVER] : []),
    },
  ]
}

function AgentCell({ item, onOpen }: { item: ShareRequest; onOpen: (item: ShareRequest) => void }) {
  const { row, request } = item
  return (
    <div className="rq-agent">
      <KindTile kind="agent" size={24} />
      <div className="tw:min-w-0">
        <ButtonInline
          type="button"
          variant="custom"
          color="custom"
          className="rq-name tw:text-foreground tw:no-underline tw:max-w-full tw:cursor-pointer tw:text-left tw:font-medium"
          title={row.name}
          aria-label={`Review “${row.name}” for ${audienceName(request)}`}
          onClick={() => onOpen(item)}
        >
          {row.name}
        </ButtonInline>
        <div className="rq-muted rq-sub">{ownerLabel(row)}</div>
      </div>
    </div>
  )
}

function columns(now: number, onOpen: (item: ShareRequest) => void): Column<ShareRequest>[] {
  return [
    {
      id: 'agent',
      header: 'Agent',
      col: { width: '31%' },
      cell: (item) => <AgentCell item={item} onOpen={onOpen} />,
    },
    {
      id: 'who',
      header: 'Shared with',
      col: { width: '21%' },
      cell: ({ request, row }) => {
        const people = peopleCount(request, row.owner_name)
        return people ? (
          <div className="tw:min-w-0">
            <div className="rq-ppl">{people}</div>
            <div className="rq-muted rq-sub">{audienceName(request)}</div>
          </div>
        ) : (
          <div className="rq-ppl">{audienceName(request)}</div>
        )
      },
    },
    {
      id: 'why',
      header: 'Why',
      col: { width: '36%' },
      cell: ({ request }) =>
        request.why ? (
          <span className="rq-why" data-testid="request-why">
            {request.why}
          </span>
        ) : (
          <span className="rq-muted">–</span>
        ),
    },
    {
      id: 'age',
      header: 'Waiting',
      className: 'num stack-end',
      headClassName: 'num stack-end',
      col: { width: '96px' },
      cell: ({ request }) => {
        const ms = waitingMs(request, now)
        return <span className={isStale(ms) ? STALE_CLASS : 'rq-muted'}>{ageText(ms)}</span>
      },
    },
  ]
}

/** The waiting requests as one row each, grouped (by severity unless asked otherwise) and
    sorted (oldest first), under the same search and filter toolbar the All agents tab has, plus a
    Display menu. A row opens the review; nothing is decided from the list. */
export function RequestList({
  items,
  openId,
  onOpen,
}: {
  items: ShareRequest[]
  openId: string | null
  onOpen: (item: ShareRequest) => void
}) {
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  const [display, setDisplay] = useRequestDisplay()
  const now = Date.now()
  const facets = useMemo(() => requestFacets(now), [now])
  const sorted = useMemo(() => sortRequests(items, display.sort), [items, display.sort])
  const toGroups = (rows: ShareRequest[]): IndexGroup<ShareRequest>[] | undefined =>
    groupRequests(rows, display.group, now)?.map((g) => ({
      key: g.key,
      label: g.severity ? <SeverityPill severity={g.severity} /> : g.label,
      countLabel: <span>{`${g.rows.length} ${g.rows.length === 1 ? 'request' : 'requests'}`}</span>,
      rows: g.rows,
    }))
  return (
    <IndexSection
      title="Waiting for a decision"
      meta={<span data-testid="request-summary">{summaryText(items, now)}</span>}
      query={{ data: sorted, isPending: false, isError: false, error: null }}
      toolbarLabel="Search and filter requests"
      search={{
        label: 'Search requests',
        placeholder: 'Search agent, owner, group…',
        value: term,
        onChange: setTerm,
        searchText: requestSearchText,
      }}
      facets={{ label: 'Filter requests', list: facets, selection, onChange: setSelection }}
      toolbarExtra={<RequestDisplay prefs={display} onChange={setDisplay} />}
      count={{ noun: 'request' }}
      nothingFound={<StateView state="nothing_found" message="No requests match these filters." />}
      body={{
        columns: columns(now, onOpen),
        rowKey: (i) => i.request.request_id,
        messages: { loading: '', empty: '' },
        tableExtraClassName: 'data-table--stack rq-table',
        selectedKey: openId,
        onRowActivate: onOpen,
        groups: toGroups,
      }}
    />
  )
}
