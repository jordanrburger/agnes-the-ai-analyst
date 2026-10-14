import { Badge } from '@keboola/design'
import { IndexCardLink, OverflowMenu, type Column, type OverflowMenuItem } from '../../patterns'
import { STATUS_INK, type StatusTone } from '../../theme/status-ink'
import { AppArt } from './appArt'
import type { DataAppRow } from './types'

type BadgeColor = 'green-inverse' | 'blue-inverse' | 'amber-inverse' | 'red' | 'gray-inverse'

const STATE_BADGE_COLOR: Record<string, BadgeColor> = {
  running: 'green-inverse',
  deploying: 'blue-inverse',
  sleeping: 'amber-inverse',
  error: 'red',
}

function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <Badge color="gray-inverse">linked</Badge>
  return <Badge color={STATE_BADGE_COLOR[row.state] ?? 'gray-inverse'}>{row.state}</Badge>
}

function Muted({ children }: { children: string }) {
  return <span className="tw:text-muted-foreground">{children}</span>
}

function lastDeployedCell(row: DataAppRow) {
  if (row.kind === 'linked' || !row.last_deploy_at) return <Muted>—</Muted>
  return <>{row.last_deploy_at.replace('T', ' ').slice(0, 16)}</>
}

export const dataAppColumns: Column<DataAppRow>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (r) => <a href={`/apps/detail/${r.slug}`}>{r.name}</a>,
  },
  { id: 'slug', header: 'Slug', cell: (r) => <code>{r.slug}</code> },
  { id: 'state', header: 'State', cell: stateBadge },
  {
    id: 'owner',
    header: 'Owner',
    cell: (r) => (r.kind === 'linked' ? <Muted>Keboola</Muted> : r.owner_email),
  },
  {
    id: 'last_deployed',
    header: 'Last deployed',
    cell: lastDeployedCell,
  },
  {
    id: 'open',
    header: 'Open',
    cell: (r) =>
      r.reachable ? (
        <a href={r.url} target="_blank" rel="noopener">
          Open ↗
        </a>
      ) : (
        <Muted>not running</Muted>
      ),
  },
]

export function stateLabel(row: DataAppRow): string {
  return row.kind === 'linked' ? 'linked' : row.state
}

export const STATE_TONE: Record<string, StatusTone> = {
  running: 'success',
  deploying: 'info',
  sleeping: 'warning',
  error: 'destructive',
}

export function ago(iso: string | null | undefined, now = Date.now()): string | null {
  if (!iso) return null
  const t = Date.parse(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`)
  if (Number.isNaN(t)) return null
  const minutes = Math.max(0, Math.round((now - t) / 60000))
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  return `${Math.round(hours / 24)} d ago`
}

export function dataAppCard(
  row: DataAppRow,
  menu: OverflowMenuItem[] = [],
  onActivate?: () => void,
) {
  const deployed = row.kind === 'linked' ? null : ago(row.last_deploy_at)
  const meta = [row.kind === 'linked' ? 'Keboola' : row.owner_email, deployed].filter(
    (part): part is string => Boolean(part),
  )
  return (
    <IndexCardLink
      href={`/apps/detail/${row.slug}`}
      onActivate={onActivate}
      media={
        row.cover_url ? (
          <img
            src={row.cover_url}
            alt=""
            loading="lazy"
            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
          />
        ) : (
          <AppArt name={row.name} slug={row.slug} description={row.effective_description} />
        )
      }
      actions={
        menu.length > 0 ? (
          <OverflowMenu label={`More actions for ${row.name}`} items={menu} />
        ) : undefined
      }
      title={row.name}
      description={row.effective_description || undefined}
      detail={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5">
          <span style={STATUS_INK[STATE_TONE[row.state] ?? 'neutral']}>{stateLabel(row)}</span>
          {meta.map((part) => (
            <span key={part}>· {part}</span>
          ))}
        </span>
      }
    />
  )
}
