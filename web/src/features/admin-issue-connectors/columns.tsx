import { StatusMark, Timestamp, TitleCell, type Column } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import type { IssueConnector } from './api'

function connectorStatus(row: IssueConnector) {
  if (!row.service_account_active)
    return <StatusMark tone="unavailable" label="Service account deactivated" quiet />
  if (!row.enabled) return <StatusMark tone="unavailable" label="Turned off" quiet />
  if (row.filing_paused_at) return <StatusMark tone="paused" label="Filing paused" quiet />
  return null
}

function settingWords(row: IssueConnector): string {
  const words = [
    row.opens_threads && 'Opens threads',
    row.shares_people && 'Shares people',
    row.answers_first && `Answers first, waits ${row.answer_timeout_minutes} min`,
  ].filter(Boolean)
  return words.length > 0 ? words.join(' · ') : 'Files reports only'
}

export const CONNECTOR_COLUMNS: Column<IssueConnector>[] = [
  {
    id: 'name',
    header: 'Issue Connector',
    cell: (row) => (
      <TitleCell
        title={row.name}
        description={
          row.match_email_domains.length > 0
            ? row.match_email_domains.join(', ')
            : 'No email domains: every poster is an external reporter'
        }
      />
    ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: connectorStatus,
  },
  { id: 'settings', header: 'Settings', cell: settingWords, compact: 'hide' },
  {
    id: 'feed',
    header: 'Last fetched events',
    cell: (row) => (row.last_feed_read_at ? <Timestamp value={row.last_feed_read_at} /> : 'Never'),
  },
  {
    id: 'unacked',
    header: 'Events not yet posted',
    cell: (row) => formatNumber(row.unacked_events ?? 0),
    compact: 'hide',
  },
]
