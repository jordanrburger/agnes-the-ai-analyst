import { ButtonInline } from '@keboola/design'
import { Check, Globe, KeyRound, PenLine, TriangleAlert } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import {
  IndexSection,
  KindTile,
  StateView,
  type Column,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { ownerLabel } from '../admin-agents/PendingBlock'
import {
  ageText,
  askedByOwner,
  askerName,
  audienceName,
  isStale,
  matchesRequest,
  peopleCount,
  requestNews,
  requestRisks,
  riskFacetValues,
  RISK_FACET_VALUES,
  summaryText,
  waitingMs,
  type ShareRequest,
} from './requests'

export const STALE_CLASS = 'tw:font-semibold tw:text-warning'

const WAITING_OVER = 'More than 2 days'
const EVERYONE = 'Everyone'
const A_GROUP = 'A group'

function requestFacets(now: number): Facet<ShareRequest>[] {
  return [
    {
      key: 'risk',
      label: 'Risk',
      multi: true,
      order: Object.values(RISK_FACET_VALUES),
      values: ({ row, request }) => riskFacetValues(row, request),
    },
    {
      key: 'who',
      label: 'Shared with',
      order: [EVERYONE, A_GROUP],
      values: ({ request }) => [request.is_everyone ? EVERYONE : A_GROUP],
    },
    {
      key: 'waiting',
      label: 'Waiting time',
      values: ({ request }) => (isStale(waitingMs(request, now)) ? [WAITING_OVER] : []),
    },
    { key: 'owner', label: 'Agent owner', values: ({ row }) => [ownerLabel(row)] },
  ]
}

function RiskCell({ item }: { item: ShareRequest }) {
  const risks = requestRisks(item.row, item.request)
  const draft = item.row.status !== 'ready'
  if (risks.length === 0 && !draft) return <span className="rq-none rq-muted">–</span>
  return (
    <div className="rq-risks">
      {risks.map((r) => (
        <span key={r.label} className="rq-risk" data-tone="risk">
          {r.icon === 'change' ? (
            <PenLine aria-hidden />
          ) : r.icon === 'acts' ? (
            <KeyRound aria-hidden />
          ) : (
            <TriangleAlert aria-hidden />
          )}
          {r.label}
        </span>
      ))}
      {draft && (
        <span className="rq-risk" data-tone="caution">
          Draft
        </span>
      )}
    </div>
  )
}

function NewsCell({ item }: { item: ShareRequest }) {
  const news = requestNews(item.row, item.request)
  if (!news.label) return <span className="rq-none rq-muted">–</span>
  if (news.tone === 'new')
    return (
      <span className="rq-news" data-tone="new">
        <span className="rq-dot" aria-hidden />
        {news.label}
      </span>
    )
  if (news.tone === 'none')
    return (
      <span className="rq-news" data-tone="none">
        <Check aria-hidden />
        {news.label}
      </span>
    )
  return <span className="rq-muted">{news.label}</span>
}

function AgentCell({ item, onOpen }: { item: ShareRequest; onOpen: (item: ShareRequest) => void }) {
  const { row, request } = item
  const sub = [
    ownerLabel(row),
    row.status === 'ready' ? 'Ready' : 'Draft',
    askedByOwner(row, request) ? '' : `Asked by ${askerName(row, request)}`,
  ].filter(Boolean)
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
        <div className="rq-muted rq-sub">{sub.join(' · ')}</div>
      </div>
    </div>
  )
}

function columns(now: number, onOpen: (item: ShareRequest) => void): Column<ShareRequest>[] {
  return [
    {
      id: 'agent',
      header: 'Agent',
      col: { width: '34%' },
      cell: (item) => <AgentCell item={item} onOpen={onOpen} />,
    },
    {
      id: 'who',
      header: 'Share with',
      col: { width: '19%' },
      className: 'rq-who',
      cell: ({ request }) => {
        const people = peopleCount(request)
        return (
          <div className="rq-aud">
            {request.is_everyone && <Globe aria-hidden />}
            <div className="tw:min-w-0">
              <div className="tw:font-medium">{audienceName(request)}</div>
              {people && <div className="rq-muted rq-sub">{people}</div>}
            </div>
          </div>
        )
      },
    },
    {
      id: 'news',
      header: "What's new",
      col: { width: '16%' },
      className: 'rq-newscol',
      cell: (item) => <NewsCell item={item} />,
    },
    {
      id: 'risk',
      header: 'Risk',
      col: { width: '19%' },
      className: 'rq-riskcol',
      cell: (item) => <RiskCell item={item} />,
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

/** The waiting requests as one row each (oldest first), under the same
    search and facet toolbar the All agents tab has. A row opens the review;
    nothing is decided from the list. */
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
  const now = Date.now()
  const facets = useMemo(() => requestFacets(now), [now])
  return (
    <IndexSection
      title="Waiting for a decision"
      meta={<span data-testid="request-summary">{summaryText(items, now)}</span>}
      query={{ data: items, isPending: false, isError: false, error: null }}
      toolbarLabel="Search and filter requests"
      search={{
        label: 'Search requests',
        placeholder: 'Search agent, owner, group…',
        value: term,
        onChange: setTerm,
        matches: matchesRequest,
      }}
      facets={{ label: 'Filter requests', list: facets, selection, onChange: setSelection }}
      count={{ noun: 'request' }}
      nothingFound={<StateView state="nothing_found" message="No requests match these filters." />}
      body={{
        columns: columns(now, onOpen),
        rowKey: (i) => i.request.request_id,
        messages: { loading: '', empty: '' },
        tableExtraClassName: 'data-table--stack rq-table',
        selectedKey: openId,
        onRowActivate: onOpen,
      }}
    />
  )
}
