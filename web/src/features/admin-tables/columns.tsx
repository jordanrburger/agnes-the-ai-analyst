import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { AppLink, StatusMark, Timestamp, TitleCell, type Column } from '../../patterns'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import { enforcementNote, modeLabel, policyEligible, reachText } from './model'
import type { TableRow } from './types'

const MUTED = 'tw:text-muted-foreground'

function syncStatus(status: string): { tone: StatusTone; label: string } {
  if (status === 'error') return { tone: 'failed', label: 'Failed' }
  if (status === 'skipped') return { tone: 'nothing-new', label: 'Skipped' }
  if (status === 'pending') return { tone: 'scheduled', label: 'Pending' }
  return { tone: 'draft', label: sentenceWord(status) }
}

export function editHref(id: string): string {
  return `/admin/tables?edit=${encodeURIComponent(id)}`
}

function SyncCell({ t }: { t: TableRow }) {
  const status = t.row.last_sync_status || 'pending'
  const precision = t.row.precision_notice
  const live = t.row.query_mode === 'remote' && status === 'ok'
  return (
    <span title={t.row.last_sync_error ?? undefined}>
      {status === 'ok' ? (
        <span className={MUTED}>{live ? 'Live' : 'Synced'}</span>
      ) : (
        <StatusMark {...syncStatus(status)} />
      )}
      {live ? (
        t.row.last_checked_at ? (
          <>
            {' · checked '}
            <Timestamp value={t.row.last_checked_at} mode="relative" />
          </>
        ) : null
      ) : t.row.last_sync ? (
        <>
          {' · '}
          <Timestamp value={t.row.last_sync} mode="relative" />
        </>
      ) : null}
      {precision && precision.length > 0 ? (
        <span
          title={`Stored as floating point, so large values can lose digits: ${precision.join(', ')}. Change the table to a full refresh or an incremental sync to store them exactly.`}
        >
          {' · '}
          <StatusMark tone="needs-you" label="Precision" />
        </span>
      ) : null}
    </span>
  )
}

function PackageCell({ t }: { t: TableRow }) {
  const packages = t.delivery?.packages ?? []
  if (packages.length === 0) return <span className={MUTED}>In no package</span>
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
  if (!policyEligible(t.row)) return <span className={MUTED}>Not available — distributed</span>
  if (!t.row.access_policy_sql) return <span className={MUTED}>No policy</span>
  return (
    <span title={t.row.access_policy_note ?? undefined}>
      <PolicyLink id={t.id}>Policy</PolicyLink>
      {t.row.access_policy_updated_at ? (
        <span className={MUTED}>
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
  return reach.alarm ? <StatusMark tone="needs-you" label={reach.text} /> : <>{reach.text}</>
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
        {t.project ? <span className={MUTED}>{' · ' + t.project}</span> : null}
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
          {note ? <span className={MUTED}>{' · ' + note}</span> : null}
        </span>
      )
    },
  },
  {
    id: 'sync',
    header: 'Sync',
    cell: (t) => (t.internal ? <span className={MUTED}>—</span> : <SyncCell t={t} />),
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
