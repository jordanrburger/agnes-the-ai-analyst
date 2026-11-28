import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@keboola/design'
import {
  AppLink,
  FactList,
  ListRow,
  LoadFailed,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  SidePanelSection,
  StateView,
  Timestamp,
  TitleCell,
  type Column,
  type Fact,
  type IndexAside,
} from '../../patterns'
import type { DataRequest, DataRequestDetail, DataRequestReport, SourceHint } from './api'

export const DATA_REQUEST_STATE_WORDS: Record<DataRequest['state'], string> = {
  open: 'Open',
  in_progress: 'In progress',
  added: 'Added',
  duplicate: 'Duplicate',
  declined: 'Declined',
}

export function peopleText(request: DataRequest, long = false): string | number {
  if (!request.found) return request.people
  const found = long ? 'found by session analysis' : 'found'
  return `${request.asked ?? 0} asked · ${request.found} ${found}`
}

export function openDataRequestColumns(
  openHref: (id: string) => string,
  showState: boolean,
): Column<DataRequest>[] {
  const state: Column<DataRequest>[] = showState
    ? [
        {
          id: 'state',
          header: 'State',
          compact: 'hide',
          cell: (row) => (row.state === 'in_progress' ? DATA_REQUEST_STATE_WORDS.in_progress : ''),
        },
      ]
    : []
  return [
    {
      id: 'what',
      header: 'Missing data',
      cell: (row) => <TitleCell href={openHref(row.id)} title={row.what} />,
    },
    ...state,
    {
      id: 'people',
      header: 'People',
      headTitle: 'How many people asked for it, and how many conversations session analysis found',
      cell: (row) => peopleText(row),
    },
    { id: 'reports', header: 'Reports', cell: (row) => row.reports },
    {
      id: 'first',
      header: 'First asked',
      cell: (row) => <Timestamp value={row.created_at} />,
    },
  ]
}

export function resolvedDataRequestColumns(
  openHref: (id: string) => string,
): Column<DataRequest>[] {
  return [
    {
      id: 'what',
      header: 'Missing data',
      cell: (row) => <TitleCell href={openHref(row.id)} title={row.what} />,
    },
    { id: 'state', header: 'Resolution', cell: (row) => DATA_REQUEST_STATE_WORDS[row.state] },
    { id: 'people', header: 'People', cell: (row) => peopleText(row) },
    { id: 'reports', header: 'Reports', cell: (row) => row.reports },
    {
      id: 'resolved',
      header: 'Resolved',
      compact: 'hide',
      cell: (row) => (row.resolved_at ? <Timestamp value={row.resolved_at} /> : '–'),
    },
  ]
}

function facts(request: DataRequest, others: DataRequest[]): Fact[] {
  const rows: Fact[] = [
    { label: 'State', value: DATA_REQUEST_STATE_WORDS[request.state] },
    { label: 'People', value: peopleText(request, true) },
    { label: 'Reports', value: request.reports },
    { label: 'First asked', value: <Timestamp value={request.created_at} /> },
  ]
  if (request.state === 'in_progress' && request.in_progress_at)
    rows.push({ label: 'In progress since', value: <Timestamp value={request.in_progress_at} /> })
  if (request.resolved_at)
    rows.push({ label: 'Resolved', value: <Timestamp value={request.resolved_at} /> })
  if (request.merged_into) {
    const target = others.find((other) => other.id === request.merged_into)
    rows.push({ label: 'Same as', value: target?.what ?? request.merged_into })
  }
  if (request.added_table_ids && request.added_table_ids.length > 0)
    rows.push({ label: 'Tables added', value: request.added_table_ids.join(', ') })
  if (request.resolution_note) rows.push({ label: 'Note', value: request.resolution_note })
  return rows
}

export function hintPlace(hint: SourceHint): string {
  const place = [hint.system, hint.location].filter(Boolean).join(' / ')
  if (place && hint.report) return `${place}, used by ${hint.report}`
  return place || (hint.report ? `Used by ${hint.report}` : '')
}

function reportNote(report: DataRequestReport): string {
  const parts = report.found_by_session_analysis
    ? ['Found by session analysis', ...(report.reporter ? [report.reporter] : [])]
    : [report.reporter ?? 'Unknown reporter']
  if (report.table_ids.length > 0) parts.push(`Tables: ${report.table_ids.join(', ')}`)
  if (report.connector) parts.push(`Connector: ${report.connector}`)
  if (report.source_hint) parts.push(`Lives in: ${hintPlace(report.source_hint)}`)
  return parts.join(' · ')
}

function WhereItLives({ detail }: { detail: DataRequestDetail | 'loading' | 'failed' }) {
  if (typeof detail === 'string' || !detail.source_hints || detail.source_hints.length === 0)
    return null
  return (
    <SidePanelSection
      title="Where it lives"
      description="What the people who asked said about where the data is, in their own words."
    >
      <LongList
        rows={detail.source_hints}
        noun={{ one: 'place', other: 'places' }}
        searchFrom={QUICK_FILTER_THRESHOLD}
        matches={(hint, term) =>
          matchesAllTerms([hint.system, hint.location, hint.report, hint.quote], term)
        }
      >
        {(visible, state) =>
          state === 'nothing_found' ? (
            <StateView state="nothing_found" message="No place matches your search." />
          ) : (
            visible.map((hint) => (
              <ListRow
                key={`${hintPlace(hint)}|${hint.quote}`}
                interactive={false}
                clamp={20}
                title={hintPlace(hint)}
                sub={hint.quote ? `“${hint.quote}”` : undefined}
              />
            ))
          )
        }
      </LongList>
    </SidePanelSection>
  )
}

function Reports({ detail }: { detail: DataRequestDetail | 'loading' | 'failed' }) {
  const queryClient = useQueryClient()
  const retry = () =>
    queryClient.refetchQueries({
      queryKey: ['improvement', 'data-requests', 'detail'],
      type: 'active',
    })
  return (
    <SidePanelSection
      title="Reports"
      description="What agents reported when they could not answer, and the conversations session analysis found stopped by the same missing data."
    >
      {detail === 'loading' ? (
        <StateView state="loading" message="Loading reports" />
      ) : detail === 'failed' ? (
        <LoadFailed what="the reports" query={{ refetch: retry }} />
      ) : detail.request_reports.length === 0 ? (
        <StateView state="empty" message="No reports." />
      ) : (
        detail.request_reports.map((report) => (
          <ListRow
            key={report.id}
            interactive={false}
            clamp={20}
            title={report.question}
            sub={report.detail}
            note={reportNote(report)}
            meta={<Timestamp value={report.created_at} />}
            action={
              report.conversation_url ? (
                <AppLink href={report.conversation_url}>Open conversation</AppLink>
              ) : undefined
            }
          />
        ))
      )}
    </SidePanelSection>
  )
}

export function dataRequestAside(
  request: DataRequest | undefined,
  detail: DataRequestDetail | 'loading' | 'failed',
  others: DataRequest[],
  handlers: {
    resolve: (request: DataRequest) => void
    markInProgress: (request: DataRequest) => void
    close: () => void
  },
): IndexAside {
  const canMark =
    request !== undefined &&
    typeof detail !== 'string' &&
    detail.id === request.id &&
    detail.can_mark_in_progress === true
  return {
    open: request !== undefined,
    label: 'Data request details',
    onClose: handlers.close,
    title: request?.what ?? '',
    focusKey: request?.id,
    bar:
      request?.state === 'open' || request?.state === 'in_progress'
        ? {
            buttons: (
              <>
                {canMark ? (
                  <Button
                    type="button"
                    size="small"
                    variant="secondary"
                    onClick={() => handlers.markInProgress(request)}
                  >
                    Mark in progress
                  </Button>
                ) : null}
                <Button type="button" size="small" onClick={() => handlers.resolve(request)}>
                  Resolve
                </Button>
              </>
            ),
          }
        : undefined,
    content: request ? (
      <>
        <FactList layout="properties" facts={facts(request, others)} />
        <WhereItLives detail={detail} />
        <Reports detail={detail} />
      </>
    ) : null,
  }
}
