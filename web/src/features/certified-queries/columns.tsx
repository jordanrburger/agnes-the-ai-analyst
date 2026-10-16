import { Badge } from '@keboola/design'
import type { MouseEvent } from 'react'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { metricPath } from '../metrics/url'
import { stateBadge } from './state'
import type { CertifiedQuery } from './types'
import { certifiedQueryPath } from './url'

export function StateBadge({ state }: { state: string }) {
  const { label, color } = stateBadge(state)
  return (
    <Badge variant="pill" color={color} data-state={state}>
      {label}
    </Badge>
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
      cell: (row) => row.owner?.email ?? row.owner?.user_id ?? 'No owner',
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
