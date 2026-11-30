import { Badge } from '@keboola/design'
import { Property } from '../data-apps-index/AppDetailsPanel'
import type { ArtifactRowData } from '../artifacts-filters/types'
import type { AppsListFacet, AppsListOrdering } from '../data-apps-index/useAppsList'
import { sortApps } from '../data-apps-index/state'
import type { AppListApp } from '../data-apps-index/types'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { identityKind, type IdentityKind } from '../data-app-detail/identityCopy'
import type { AdminAppRow } from './api'

const IDENTITY_WORDS: Record<IdentityKind, string> = {
  owner: 'owner',
  viewer: 'viewer',
  service_account: 'service account',
}

export const ADMIN_SORTS = ['idle', 'name', 'owner'] as const

const adminOf = (app: AppListApp): AdminAppRow | undefined => app.admin

export const ADMIN_ORDERING: AppsListOrdering = {
  items: [
    { value: 'idle', label: 'Days unused' },
    { value: 'name', label: 'Name' },
    { value: 'owner', label: 'Owner' },
  ],
  fallback: 'idle',
  sort: (apps, id) => {
    if (id === 'name') return sortApps(apps, 'name')
    if (id === 'owner') return [...apps].sort((a, b) => a.owner_email.localeCompare(b.owner_email))
    return [...apps].sort((a, b) => (adminOf(b)?.idle_days ?? -1) - (adminOf(a)?.idle_days ?? -1))
  },
}

export const SERVICE_APP = 'Service app'
export const NOT_SERVICE_APP = 'Not a service app'

export const ADMIN_FACETS: AppsListFacet[] = [
  { key: 'owner', label: 'Owner', values: (app) => [app.owner_email] },
  {
    key: 'type',
    label: 'Type',
    values: (app) => [app.service_account ? SERVICE_APP : NOT_SERVICE_APP],
    order: [SERVICE_APP, NOT_SERVICE_APP],
  },
]

function IdentityCell({ app }: { app: AppListApp }) {
  const account = app.service_account
  if (!account) return <>{IDENTITY_WORDS[identityKind(app.data_identity)]}</>
  return (
    <span>
      Runs as{' '}
      <AppLink href={`/admin/service-accounts/${encodeURIComponent(account.id)}`}>
        {account.name ?? 'a service account'}
      </AppLink>
    </span>
  )
}

function idleText(days: number | null | undefined): string | null {
  if (days === null || days === undefined) return null
  return `unused for ${pluralize(days, 'day')}`
}

function LastUsedCell({ app }: { app: AppListApp }) {
  if (app.kind === 'linked') return <span className="tw:text-muted-foreground">—</span>
  const idle = idleText(adminOf(app)?.idle_days)
  return (
    <span className="tw:flex tw:flex-col">
      {app.last_request_at ? (
        <Timestamp value={app.last_request_at} />
      ) : (
        <span className="tw:text-muted-foreground">Never</span>
      )}
      {idle && <small className="tw:text-muted-foreground">{idle}</small>}
    </span>
  )
}

const rowApp = (row: ArtifactRowData) => row.app as AppListApp

export const ADMIN_COLUMNS: Column<ArtifactRowData>[] = [
  {
    id: 'last_used',
    header: 'Last used',
    cell: (row) => <LastUsedCell app={rowApp(row)} />,
    col: { width: '140px' },
  },
  {
    id: 'identity',
    header: 'Data identity',
    cell: (row) => <IdentityCell app={rowApp(row)} />,
    col: { width: '160px' },
  },
]

export function AdminFacts({ app }: { app: AppListApp }) {
  const admin = adminOf(app)
  if (!admin) return null
  return (
    <>
      {app.kind !== 'linked' && (
        <Property label="Last used">
          <LastUsedCell app={app} />
        </Property>
      )}
      <Property label="Data identity">
        <IdentityCell app={app} />
      </Property>
      {app.service_account && (
        <Property label="Type">
          <Badge color="teal-inverse">{SERVICE_APP}</Badge>
        </Property>
      )}
      {app.kind !== 'linked' && (
        <Property label="Tables">{pluralize(admin.tables, 'table')} collected</Property>
      )}
      {admin.trashed_at && (
        <Property label="In trash">
          <Timestamp value={admin.trashed_at} />
          {admin.trashed_by_email ? ` · ${admin.trashed_by_email}` : ''}
        </Property>
      )}
    </>
  )
}

export function validateAdminAppsSearch(raw: Record<string, unknown>) {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const sort = text(raw.sort)
  const q = text(raw.q)
  const state = text(raw.state)
  const hosting = text(raw.hosting)
  const owner = text(raw.owner)
  const type = text(raw.type)
  const sel = text(raw.sel)
  return {
    ...(q && { q }),
    ...(state && { state }),
    ...(hosting && { hosting }),
    ...(owner && { owner }),
    ...(type && { type }),
    ...(sel && { sel }),
    ...(raw.layout === 'list' && { layout: 'list' as const }),
    ...(sort && sort !== 'idle' && (ADMIN_SORTS as readonly string[]).includes(sort) && { sort }),
  }
}
