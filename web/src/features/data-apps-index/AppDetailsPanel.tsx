import { Button } from '@keboola/design'
import {
  Building2,
  ExternalLink,
  History,
  Lock,
  Maximize2,
  Rocket,
  Undo2,
  Users,
  XCircle,
} from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { OverflowMenu, SidePanel, Timestamp, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { STATUS_INK } from '../../theme/status-ink'
import { dataAppDetailApi } from '../data-app-detail/api'
import type { DataAppDeployment, DataAppDetail } from '../data-app-detail/types'
import { AppThumb } from './appArt'
import { STATE_TONE, stateLabel } from './columns'
import { opensOf, type DataAppRow } from './types'

const ICON = 16

const SECTION_STYLE = {
  display: 'flex',
  flexDirection: 'column',
  gap: 12,
  borderTop: '1px solid var(--ds-border)',
  paddingTop: 20,
} as const

function dataAndFiles(row: DataAppRow, fileCount: number | undefined): string {
  const parts = [row.data_identity === 'viewer' ? "Each viewer's own grants" : "The owner's grants"]
  if (fileCount !== undefined) parts.push(fileCount === 1 ? '1 file' : `${fileCount} files`)
  return parts.join(' · ')
}

function accessOf(app: DataAppDetail | undefined): { icon: ReactNode; label: string } | null {
  if (!app) return null
  if (app.visibility === 'workspace') {
    return { icon: <Building2 aria-hidden size={ICON} />, label: 'Everyone signed in' }
  }
  if (app.visibility === 'shared') {
    return { icon: <Users aria-hidden size={ICON} />, label: 'Specific groups' }
  }
  return { icon: <Lock aria-hidden size={ICON} />, label: 'Only the owner' }
}

interface ActivityItem {
  id: string
  icon: ReactNode
  text: string
  when: ReactNode
}

function activityOf(d: DataAppDeployment): ActivityItem {
  const sha = d.sha ? d.sha.slice(0, 7) : null
  const when = d.started_at ? <Timestamp value={d.started_at} /> : null
  if (d.state === 'failed') {
    return {
      id: d.id,
      icon: <XCircle aria-hidden size={ICON} />,
      text: `Deploy failed${sha ? ` · ${sha}` : ''}`,
      when,
    }
  }
  if (d.state === 'deploying') {
    return { id: d.id, icon: <Rocket aria-hidden size={ICON} />, text: 'Deploying…', when }
  }
  const approved = d.approval_state === 'final' ? ' · approved' : ''
  if (d.trigger === 'rollback') {
    return {
      id: d.id,
      icon: <Undo2 aria-hidden size={ICON} />,
      text: `Rolled back to ${sha ?? 'an earlier version'}${approved}`,
      when,
    }
  }
  return {
    id: d.id,
    icon: <History aria-hidden size={ICON} />,
    text: `Deployed ${sha ?? 'a version'}${approved}`,
    when,
  }
}

function Property({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <span className="tw:text-sm tw:text-muted-foreground">{label}</span>
      <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm">{children}</span>
    </>
  )
}

export function AppDetailsPanel({
  api,
  row,
  canManage,
  onClose,
  onShare,
}: {
  api: ApiClient
  row: DataAppRow | null
  canManage: boolean
  onClose: () => void
  onShare: (row: DataAppRow) => void
}) {
  const slug = row?.slug ?? ''
  const hosted = row?.kind === 'hosted'
  const detail = useQuery({
    queryKey: ['data-app-panel', slug],
    enabled: row !== null,
    queryFn: () =>
      unwrap(
        api.GET('/api/data-apps/{slug}', { params: { path: { slug } } }),
      ) as Promise<DataAppDetail>,
  })
  const deployments = useQuery({
    queryKey: ['data-app-panel-deployments', slug],
    enabled: row !== null && hosted && canManage,
    queryFn: () => dataAppDetailApi(api).deployments(slug),
  })
  const files = useQuery({
    queryKey: ['data-app-panel-files', slug],
    enabled: row !== null && hosted && canManage,
    retry: false,
    queryFn: () => dataAppDetailApi(api).files(slug),
  })
  const app = detail.data
  const access = accessOf(app)
  const opens = row ? opensOf(row) : null

  const activity: ActivityItem[] = []
  if (hosted) {
    const list = deployments.data?.deployments ?? []
    if (list.length > 0) activity.push(...list.slice(0, 5).map(activityOf))
    else if (app?.last_deployment) {
      activity.push(activityOf(app.last_deployment as unknown as DataAppDeployment))
    }
  }

  const copyLink = () => {
    if (!row) return
    void navigator.clipboard
      .writeText(new URL(row.url, window.location.origin).toString())
      .then(() => toast('Link copied', 'success'))
  }
  const menu: OverflowMenuItem[] = row
    ? [
        { label: 'Copy link', onSelect: copyLink },
        { label: canManage ? 'Open settings' : 'More details', href: `/apps/detail/${row.slug}` },
      ]
    : []

  return (
    <SidePanel open={row !== null} onOpenChange={(next) => !next && onClose()} title="App details">
      {row && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 22, paddingBottom: 24 }}>
          <div
            style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 4 }}
          >
            {canManage && hosted && (
              <Button type="button" variant="secondary" onClick={() => onShare(row)}>
                Share
              </Button>
            )}
            {row.reachable && (
              <Button asChild variant="invisible" size="icon">
                <a
                  href={row.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Open ${row.name}`}
                  title="Open"
                >
                  <ExternalLink aria-hidden size={ICON} />
                </a>
              </Button>
            )}
            <OverflowMenu label={`More actions for ${row.name}`} items={menu} />
            <Button asChild variant="invisible" size="icon">
              <a
                href={`/apps/detail/${row.slug}`}
                aria-label={canManage ? 'Open the settings page' : 'Open the app page'}
                title={canManage ? 'Settings page' : 'App page'}
              >
                <Maximize2 aria-hidden size={ICON} />
              </a>
            </Button>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <AppThumb
              name={row.name}
              slug={row.slug}
              description={row.effective_description}
              coverUrl={row.cover_url}
            />
            <h2 className="tw:m-0 tw:text-xl tw:font-semibold tw:leading-tight">{row.name}</h2>
          </div>

          <p
            className="tw:m-0 tw:text-sm tw:leading-relaxed tw:text-muted-foreground"
            style={{
              display: '-webkit-box',
              WebkitLineClamp: 3,
              WebkitBoxOrient: 'vertical',
              overflow: 'hidden',
            }}
          >
            {row.effective_description || (
              <>
                No description yet.{' '}
                {canManage && hosted && <a href={`/apps/detail/${row.slug}`}>Add one</a>}
              </>
            )}
          </p>

          <div
            style={{
              display: 'grid',
              alignItems: 'center',
              gridTemplateColumns: '120px 1fr',
              rowGap: 16,
            }}
          >
            <Property label="Status">
              <span style={STATUS_INK[STATE_TONE[row.state] ?? 'neutral']}>{stateLabel(row)}</span>
            </Property>
            {access && (
              <Property label="Access">
                {access.icon}
                {access.label}
              </Property>
            )}
            <Property label="Owner">{row.kind === 'linked' ? 'Keboola' : row.owner_email}</Property>
            {hosted && (
              <Property label="Data and files">{dataAndFiles(row, files.data?.count)}</Property>
            )}
            {opens && (
              <Property label="Opens">
                {opens.total} · {opens.people} {opens.people === 1 ? 'person' : 'people'}
              </Property>
            )}
            <Property label="Edited">
              <Timestamp value={row.updated_at} />
            </Property>
          </div>

          {hosted && (
            <section aria-label="Activity" style={SECTION_STYLE}>
              <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Activity</h3>
              {activity.length === 0 ? (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Not deployed yet.</p>
              ) : (
                <ul
                  style={{
                    margin: 0,
                    padding: 0,
                    listStyle: 'none',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 12,
                  }}
                >
                  {activity.map((item) => (
                    <li key={item.id} className="tw:flex tw:items-center tw:gap-3 tw:text-sm">
                      <span className="tw:text-muted-foreground">{item.icon}</span>
                      <span className="tw:flex-1">{item.text}</span>
                      {item.when && <span className="tw:text-muted-foreground">{item.when}</span>}
                    </li>
                  ))}
                </ul>
              )}
              {canManage && (
                <a className="tw:text-sm" href={`/apps/detail/${row.slug}#deployments`}>
                  All deployments and changes
                </a>
              )}
            </section>
          )}

          <div style={SECTION_STYLE}>
            <Button asChild variant="secondary">
              <a href={`/apps/detail/${row.slug}`}>
                {canManage && hosted ? 'Open settings page' : 'Open app page'}
              </a>
            </Button>
            {canManage && hosted && (
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                Logs, deployments, secrets, files and runtime settings are there.
              </p>
            )}
          </div>
        </div>
      )}
    </SidePanel>
  )
}
