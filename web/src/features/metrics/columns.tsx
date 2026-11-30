import type { MouseEvent } from 'react'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { approvalStatus, approverLabel, attentionLabel } from './state'
import type { MetricRow } from './types'
import { metricPath } from './url'
import { StatusMark } from '../../patterns/StatusMark'
import { DELETED_USER_LABEL } from '../../patterns/personLabel'

export function metricTitle(row: MetricRow): string {
  return row.display_name || row.name || row.id
}

export function StateBadge({ state }: { state: string }) {
  const { label, tone } = approvalStatus(state)
  return (
    <span data-state={state}>
      <StatusMark tone={tone} label={label} />
    </span>
  )
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function metricColumns(
  governance: boolean,
  onOpen: (row: MetricRow) => void,
  fromChat?: string,
  showReasons = false,
): Column<MetricRow>[] {
  const columns: Column<MetricRow>[] = [
    {
      id: 'metric',
      header: 'Metric',
      cell: (row) => (
        <AppLink
          href={metricPath(row.id) + (fromChat ? `?from_chat=${encodeURIComponent(fromChat)}` : '')}
          onClick={(event) => {
            if (!isPlainClick(event)) return
            event.preventDefault()
            onOpen(row)
          }}
        >
          {metricTitle(row)}
        </AppLink>
      ),
    },
    {
      id: 'domain',
      header: 'Domain',
      cell: (row) => row.domain || '',
    },
    {
      id: 'model',
      header: 'Model',
      cell: (row) => row.model?.title ?? 'Defined directly',
    },
    {
      id: 'source',
      header: 'Source',
      cell: (row) => row.source ?? '',
    },
  ]
  if (!governance) return columns
  return [
    ...columns,
    ...(showReasons
      ? [
          {
            id: 'reasons',
            header: 'Why it needs attention',
            cell: (row: MetricRow) => (
              <span className="tw:flex tw:flex-wrap tw:gap-1">
                {(row.attention_reasons ?? []).map((code) => (
                  <span key={code} data-reason={code}>
                    <StatusMark tone="needs-you" label={attentionLabel(code)} />
                  </span>
                ))}
              </span>
            ),
          },
        ]
      : []),
    {
      id: 'owner',
      header: 'Owner',
      cell: (row) => {
        const owner = row.approval?.owner
        return owner ? (
          <span title={owner.email ? undefined : owner.user_id}>
            {owner.email || <StatusMark tone="unavailable" label={DELETED_USER_LABEL} />}
          </span>
        ) : (
          'No owner'
        )
      },
    },
    {
      id: 'state',
      header: 'Approval',
      cell: (row) => (row.approval ? <StateBadge state={row.approval.state} /> : null),
    },
    {
      id: 'approved',
      header: 'Approved by / at',
      cell: (row) =>
        row.approval?.approved_at ? (
          <>
            {approverLabel(row.approval)} · <Timestamp value={row.approval.approved_at} />
          </>
        ) : (
          ''
        ),
    },
  ]
}
