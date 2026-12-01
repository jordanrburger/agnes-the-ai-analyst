import { ButtonInline } from '@keboola/design'
import { useMemo, useState } from 'react'
import {
  IndexSection,
  StatusMark,
  type Column,
  type Facet,
  type FacetSelection,
  type IndexGroup,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { RequestDisplay, useRequestDisplay } from './RequestDisplay'
import {
  REQUEST_KIND_LABEL,
  askedText,
  groupRequests,
  isStale,
  requestAudience,
  requestGets,
  requestId,
  requestKind,
  requestName,
  requestOwner,
  requestSearchText,
  requestSeed,
  sharedWithParts,
  sortRequests,
  summaryText,
  waitingMs,
  type AnyRequest,
} from './requests'
import { SEVERITIES, SEVERITY_LABEL } from './reviewModel'
import { SeverityPill } from './SeverityPill'
import { pluralize } from '../../patterns/pluralize'
import { useUrlSearchTerm } from '../../patterns/listState'

const WAITING_OVER = 'More than 2 days'
const EVERYONE = 'Everyone'
const A_GROUP = 'A group'

function requestFacets(now: number): Facet<AnyRequest>[] {
  return [
    {
      key: 'kind',
      label: 'Kind',
      order: [REQUEST_KIND_LABEL.agent, REQUEST_KIND_LABEL.template],
      values: (item) => [REQUEST_KIND_LABEL[requestKind(item)]],
    },
    {
      key: 'severity',
      label: 'Severity',
      options: SEVERITIES.map((s) => SEVERITY_LABEL[s]),
      order: SEVERITIES.map((s) => SEVERITY_LABEL[s]),
      values: (item) => {
        const severity = requestAudience(item).severity
        return severity ? [SEVERITY_LABEL[severity]] : []
      },
    },
    {
      key: 'who',
      label: 'Shared with',
      order: [EVERYONE, A_GROUP],
      values: (item) => [requestAudience(item).is_everyone ? EVERYONE : A_GROUP],
    },
    { key: 'owner', label: 'Owner', values: (item) => [requestOwner(item)] },
    {
      key: 'waiting',
      label: 'Waiting time',
      values: (item) => (isStale(waitingMs(requestAudience(item), now)) ? [WAITING_OVER] : []),
    },
  ]
}

function NameCell({ item, onOpen }: { item: AnyRequest; onOpen: (item: AnyRequest) => void }) {
  const name = requestName(item)
  return (
    <div className="rq-agent">
      <AgentAvatar seed={requestSeed(item)} size={24} />
      <div className="tw:min-w-0">
        <ButtonInline
          type="button"
          variant="custom"
          color="custom"
          className="rq-name tw:text-foreground tw:no-underline tw:max-w-full tw:cursor-pointer tw:text-left tw:font-medium"
          title={name}
          aria-label={`Review “${name}” for ${sharedWithParts(item).group}`}
          onClick={() => onOpen(item)}
        >
          {name}
        </ButtonInline>
        <div className="rq-muted rq-sub">{requestOwner(item)}</div>
      </div>
    </div>
  )
}

function columns(now: number, onOpen: (item: AnyRequest) => void): Column<AnyRequest>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      col: { width: '28%' },
      cell: (item) => <NameCell item={item} onOpen={onOpen} />,
    },
    {
      id: 'kind',
      header: 'Kind',
      col: { width: '10%' },
      cell: (item) => <span className="rq-muted">{REQUEST_KIND_LABEL[requestKind(item)]}</span>,
    },
    {
      id: 'who',
      header: 'Shared with',
      col: { width: '21%' },
      cell: (item) => {
        const { group, people } = sharedWithParts(item)
        return (
          <div className="tw:min-w-0">
            <div className="rq-ppl">{group}</div>
            {people && <div className="rq-muted rq-sub">{people}</div>}
          </div>
        )
      },
    },
    {
      id: 'gets',
      header: 'What they get',
      col: { width: '29%' },
      cell: (item) => {
        const gets = requestGets(item)
        return gets ? (
          <span className="rq-why" data-testid="request-why">
            {gets}
          </span>
        ) : (
          <span className="rq-muted">–</span>
        )
      },
    },
    {
      id: 'age',
      header: 'Asked',
      className: 'rq-asked stack-end',
      headClassName: 'rq-asked stack-end',
      col: { width: '96px' },
      cell: (item) => {
        const audience = requestAudience(item)
        const ms = waitingMs(audience, now)
        return isStale(ms) ? (
          <StatusMark tone="needs-you" label={askedText(audience, now)} />
        ) : (
          <span className="rq-muted">{askedText(audience, now)}</span>
        )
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
  items: AnyRequest[]
  openId: string | null
  onOpen: (item: AnyRequest) => void
}) {
  const { term, setTerm } = useUrlSearchTerm()
  const [selection, setSelection] = useState<FacetSelection>({})
  const [display, setDisplay] = useRequestDisplay()
  const now = Date.now()
  const facets = useMemo(() => requestFacets(now), [now])
  const sorted = useMemo(() => sortRequests(items, display.sort), [items, display.sort])
  const toGroups = (rows: AnyRequest[]): IndexGroup<AnyRequest>[] | undefined =>
    groupRequests(rows, display.group, now)?.map((g) => ({
      key: g.key,
      label: g.severity ? <SeverityPill severity={g.severity} /> : g.label,
      countLabel: <span>{pluralize(g.rows.length, 'request')}</span>,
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
        placeholder: 'Search name, owner, group…',
        value: term,
        onChange: setTerm,
        searchText: requestSearchText,
      }}
      facets={{ label: 'Filter requests', list: facets, selection, onChange: setSelection }}
      toolbarExtra={<RequestDisplay prefs={display} onChange={setDisplay} />}
      count={{ noun: 'request' }}
      nothingFound="No requests match these filters."
      body={{
        columns: columns(now, onOpen),
        rowKey: requestId,
        messages: { loading: '', empty: '' },
        tableExtraClassName: 'data-table--stack rq-table',
        selectedKey: openId,
        onRowActivate: onOpen,
        groups: toGroups,
      }}
    />
  )
}
