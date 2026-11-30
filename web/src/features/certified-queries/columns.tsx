import type { MouseEvent } from 'react'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { metricPath } from '../metrics/url'
import { certificationStatus } from './state'
import type { CertifiedQuery } from './types'
import { certifiedQueryPath } from './url'
import { StatusMark } from '../../patterns/StatusMark'
import { DELETED_USER_LABEL } from '../../patterns/personLabel'

export function StateBadge({ state }: { state: string }) {
  const { label, tone } = certificationStatus(state)
  return (
    <span data-state={state}>
      <StatusMark tone={tone} label={label} />
    </span>
  )
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function queryColumns(onOpen: (row: CertifiedQuery) => void): Column<CertifiedQuery>[] {
  return [
    {
      id: 'title',
      header: 'Title',
      cell: (row) => (
        <AppLink
          href={certifiedQueryPath(row.slug)}
          onClick={(event) => {
            if (!isPlainClick(event)) return
            event.preventDefault()
            onOpen(row)
          }}
        >
          {row.title}
        </AppLink>
      ),
    },
    { id: 'slug', header: 'Slug', cell: (row) => <code>{row.slug}</code> },
    {
      id: 'metric',
      header: 'Metric',
      cell: (row) =>
        row.metric_id ? <AppLink href={metricPath(row.metric_id)}>{row.metric_id}</AppLink> : '',
    },
    {
      id: 'owner',
      header: 'Owner',
      cell: ({ owner }) =>
        owner ? (
          <span title={owner.email ? undefined : owner.user_id}>
            {owner.email || <StatusMark tone="unavailable" label={DELETED_USER_LABEL} />}
          </span>
        ) : (
          'No owner'
        ),
    },
    {
      id: 'state',
      header: 'State',
      cell: (row) => <StateBadge state={row.certification.state} />,
    },
    {
      id: 'certified',
      header: 'Certified at',
      cell: (row) => <Timestamp value={row.certification.certified_at} />,
    },
  ]
}
