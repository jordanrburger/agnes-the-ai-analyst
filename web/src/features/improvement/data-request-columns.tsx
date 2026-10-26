import { Button } from '@keboola/design'
import {
  FactList,
  ListRow,
  SidePanelSection,
  StateView,
  Timestamp,
  TitleCell,
  type Column,
  type Fact,
  type IndexAside,
} from '../../patterns'
import type { DataRequest, DataRequestDetail, DataRequestReport } from './api'

export const DATA_REQUEST_STATE_WORDS: Record<DataRequest['state'], string> = {
  open: 'Open',
  added: 'Added',
  duplicate: 'Duplicate',
  declined: 'Declined',
}

export function dataRequestSearchText(row: DataRequest): string {
  return row.what
}

export function openDataRequestColumns(openHref: (id: string) => string): Column<DataRequest>[] {
  return [
    {
      id: 'what',
      header: 'Missing data',
      cell: (row) => <TitleCell href={openHref(row.id)} title={row.what} />,
    },
    {
      id: 'people',
      header: 'People',
      headTitle: 'How many people ran into it',
      cell: (row) => row.people,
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
    { id: 'people', header: 'People', cell: (row) => row.people },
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
    { label: 'People', value: request.people },
    { label: 'Reports', value: request.reports },
    { label: 'First asked', value: <Timestamp value={request.created_at} /> },
  ]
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

function reportNote(report: DataRequestReport): string {
  const parts = [report.reporter ?? 'Unknown reporter']
  if (report.table_ids.length > 0) parts.push(`Tables: ${report.table_ids.join(', ')}`)
  if (report.connector) parts.push(`Connector: ${report.connector}`)
  return parts.join(' · ')
}

function Reports({ detail }: { detail: DataRequestDetail | 'loading' | 'failed' }) {
  return (
    <SidePanelSection
      title="Reports"
      description="What agents reported when they could not answer."
    >
      {detail === 'loading' ? (
        <StateView state="loading" message="Loading reports" />
      ) : detail === 'failed' ? (
        <StateView
          state="failed"
          message="Could not load the reports. Reload the page to try again."
        />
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
  handlers: { resolve: (request: DataRequest) => void; close: () => void },
): IndexAside {
  return {
    open: request !== undefined,
    label: 'Data request details',
    onClose: handlers.close,
    title: request?.what ?? '',
    focusKey: request?.id,
    bar:
      request?.state === 'open'
        ? {
            buttons: (
              <Button type="button" size="small" onClick={() => handlers.resolve(request)}>
                Resolve
              </Button>
            ),
          }
        : undefined,
    content: request ? (
      <>
        <FactList layout="properties" facts={facts(request, others)} />
        <Reports detail={detail} />
      </>
    ) : null,
  }
}
