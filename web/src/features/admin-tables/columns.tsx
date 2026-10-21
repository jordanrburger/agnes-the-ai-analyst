import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { AppLink, Timestamp, TitleCell, type Column } from '../../patterns'
import { STATUS_INK, type StatusTone } from '../../theme/status-ink'
import { enforcementNote, modeLabel, policyEligible, reachText } from './model'
import type { TableRow } from './types'

const MUTED = STATUS_INK.neutral

const SYNC_TONE: Record<string, StatusTone> = {
  ok: 'success',
  error: 'destructive',
  skipped: 'warning',
  pending: 'neutral',
}

const SYNC_LABEL: Record<string, string> = {
  ok: 'Synced',
  error: 'Failed',
  skipped: 'Skipped',
  pending: 'Pending',
}

export function editHref(id: string): string {
  return `/admin/tables?edit=${encodeURIComponent(id)}`
}

function SyncCell({ t }: { t: TableRow }) {
  const status = t.row.last_sync_status || 'pending'
  return (
    <span title={t.row.last_sync_error ?? undefined}>
      <span style={STATUS_INK[SYNC_TONE[status] ?? 'neutral']}>{SYNC_LABEL[status] ?? status}</span>
      {t.row.last_sync ? (
        <>
          {' · '}
          <Timestamp value={t.row.last_sync} mode="relative" />
        </>
      ) : null}
    </span>
  )
}

function PackageCell({ t }: { t: TableRow }) {
  const packages = t.delivery?.packages ?? []
  if (packages.length === 0) return <span style={MUTED}>In no package</span>
  return (
    <>
      {packages.map((p, i) => (
        <span key={p.id}>
          {i > 0 ? ', ' : null}
          <AppLink href={`/admin/data-packages/${encodeURIComponent(p.id)}`}>
            {p.name || p.id}
          </AppLink>
        </span>
      ))}
    </>
  )
}

function PolicyLink({ id, children }: { id: string; children: ReactNode }) {
  return (
    <Link from="/admin/tables" to="." search={(prev) => ({ ...prev, policy: id })}>
      {children}
    </Link>
  )
}

function AccessCell({ t }: { t: TableRow }) {
  if (!policyEligible(t.row)) return <span style={MUTED}>Not available — distributed</span>
  if (!t.row.access_policy_sql) return <span style={MUTED}>No policy</span>
  return (
    <span title={t.row.access_policy_note ?? undefined}>
      <PolicyLink id={t.id}>Policy</PolicyLink>
      {t.row.access_policy_updated_at ? (
        <span style={MUTED}>
          {' · '}
          {t.row.access_policy_updated_by ? `${t.row.access_policy_updated_by}, ` : null}
          <Timestamp value={t.row.access_policy_updated_at} />
        </span>
      ) : null}
    </span>
  )
}

function ReachCell({ t }: { t: TableRow }) {
  const reach = reachText(t)
  return <span style={reach.alarm ? STATUS_INK.destructive : undefined}>{reach.text}</span>
}

export const TABLE_COLUMNS: Column<TableRow>[] = [
  {
    id: 'table',
    header: 'Table',
    cell: (t) =>
      t.internal ? (
        <span>{t.name}</span>
      ) : (
        <TitleCell href={editHref(t.id)} title={t.name} description={t.row.bucket} />
      ),
  },
  {
    id: 'source',
    header: 'Source',
    cell: (t) => (
      <span>
        {t.row.source_type ?? '—'}
        {t.project ? <span style={MUTED}>{' · ' + t.project}</span> : null}
      </span>
    ),
  },
  {
    id: 'mode',
    header: 'Mode',
    cell: (t) => {
      const note = enforcementNote(t.row)
      return (
        <span>
          {modeLabel(t.row)}
          {note ? <span style={MUTED}>{' · ' + note}</span> : null}
        </span>
      )
    },
  },
  {
    id: 'sync',
    header: 'Sync',
    cell: (t) => (t.internal ? <span style={MUTED}>—</span> : <SyncCell t={t} />),
  },
  {
    id: 'package',
    header: 'Data package',
    cell: (t) => (t.internal ? null : <PackageCell t={t} />),
  },
  {
    id: 'access',
    header: 'Access policy',
    cell: (t) => (t.internal ? null : <AccessCell t={t} />),
  },
  { id: 'reach', header: 'Reaches', cell: (t) => (t.internal ? null : <ReachCell t={t} />) },
]
