import { ResourceName, StatusMark, Timestamp, type Column } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import type { IssueConnector } from './api'

export const STALLED_AFTER_MS = 15 * 60 * 1000

export function feedStalled(row: IssueConnector, now: number = Date.now()): boolean {
  if (!row.enabled || !row.service_account_active || row.filing_paused_at) return false
  const since = row.last_feed_read_at ?? row.created_at
  return now - new Date(since).getTime() > STALLED_AFTER_MS
}

function sentence(text: string): string {
  const trimmed = text.trim()
  if (!trimmed) return trimmed
  const first = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?]$/.test(first) ? first : `${first}.`
}

export function pausedReason(row: IssueConnector): string {
  return row.filing_paused_reason ? sentence(row.filing_paused_reason) : 'Filing was paused.'
}

function connectorProblem(row: IssueConnector, activateHint: string) {
  if (!row.service_account_active)
    return {
      mark: <StatusMark tone="unavailable" label="Service account deactivated" quiet />,
      reason: activateHint,
    }
  if (!row.enabled)
    return {
      mark: <StatusMark tone="unavailable" label="Turned off" quiet />,
      reason: 'Turn it on in Edit.',
    }
  if (row.filing_paused_at)
    return {
      mark: <StatusMark tone="needs-you" label="Filing paused" quiet />,
      reason: `${pausedReason(row)} Resume filing from its menu.`,
    }
  if (feedStalled(row))
    return {
      mark: <StatusMark tone="needs-you" label="Feed stalled" quiet />,
      reason: 'Check that it runs and its token works.',
    }
  return undefined
}

function settingWords(row: IssueConnector): string {
  const words = [
    row.opens_threads && 'Opens threads',
    row.shares_people && 'Shares people',
    row.answers_first && `Answers first, waits ${row.answer_timeout_minutes} min`,
  ].filter(Boolean)
  return words.length > 0 ? words.join(' · ') : 'Files reports only'
}

function lastRead(row: IssueConnector) {
  return row.last_feed_read_at ? <Timestamp value={row.last_feed_read_at} /> : 'Never'
}

const DOMAINS_SHOWN = 3

function domainWords(row: IssueConnector): string {
  const domains = row.match_email_domains
  if (domains.length === 0) return 'No email domains: every poster is an external reporter'
  if (domains.length <= DOMAINS_SHOWN) return domains.join(', ')
  return `${domains.slice(0, DOMAINS_SHOWN).join(', ')} and ${pluralize(domains.length - DOMAINS_SHOWN, 'more domain')}, all listed in Edit`
}

function NameCell({
  row,
  shown,
  activateHint,
}: {
  row: IssueConnector
  shown: ReadonlySet<string>
  activateHint: string
}) {
  const problem = connectorProblem(row, activateHint)
  const lines = [
    problem && (
      <span key="status">
        {problem.mark}
        {problem.reason && <> {problem.reason}</>}
      </span>
    ),
    <span key="settings">{settingWords(row)}</span>,
    !shown.has('feed') && (
      <span key="feed">
        {row.last_feed_read_at ? (
          <>
            Feed read <Timestamp value={row.last_feed_read_at} />
          </>
        ) : (
          'Feed never read'
        )}{' '}
        · {pluralize(row.unacked_events ?? 0, 'event')} not yet posted
      </span>
    ),
  ].filter(Boolean)
  const words = domainWords(row)
  const allDomains = row.match_email_domains.join(', ')
  return (
    <ResourceName
      title={row.name}
      meta={<span title={allDomains || words}>{words}</span>}
      titleLines={3}
      metaLines={4}
      detail={lines.length > 0 ? <span className="tw:flex tw:flex-col">{lines}</span> : undefined}
    />
  )
}

export const connectorColumns = (activateHint: string): Column<IssueConnector>[] => [
  {
    id: 'name',
    header: 'Issue Connector',
    cell: (row, shown) => <NameCell row={row} shown={shown} activateHint={activateHint} />,
  },
  {
    id: 'feed',
    header: 'Feed last read',
    headTitle: 'When it last read its feed',
    cell: lastRead,
    compact: 'hide',
    col: { width: '136px' },
  },
  {
    id: 'unacked',
    header: 'Events not yet posted',
    headTitle: 'Events it has not posted yet',
    cell: (row) => formatNumber(row.unacked_events ?? 0),
    compact: 'hide',
    col: { width: '176px' },
  },
]
