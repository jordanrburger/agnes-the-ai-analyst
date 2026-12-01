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
import { AppLink, OverflowMenu, SidePanel, Timestamp, type OverflowMenuItem } from '../../patterns'
import { copyText } from '../../patterns/useCopy'
import { dataAppDetailApi } from '../data-app-detail/api'
import { ownerNameOf, readsAs, whatYouSee, whoCanOpen } from '../data-app-detail/accessWords'
import type { DataAppDeployment, DataAppDetail } from '../data-app-detail/types'
import { AppThumb, authorCoverUrl } from './appArt'
import { stateBadge } from './columns'
import { opensOf, ownerOf, type DataAppRow } from './types'
import { pluralize } from '../../patterns/pluralize'
import { TEXT_LINK } from '../../patterns/textLink'

const ICON = 16

const defaultDetailsHref = (row: DataAppRow) => `/apps/detail/${row.slug}`

const SECTION_STYLE = {
  display: 'flex',
  flexDirection: 'column',
  gap: 12,
  borderTop: '1px solid var(--ds-border)',
  paddingTop: 20,
} as const

function dataAndFiles(
  row: DataAppRow,
  app: DataAppDetail | undefined,
  fileCount: number | undefined,
): string {
  const account = app?.service_account ?? row.service_account
  const parts = [
    (row.can_edit ? readsAs : whatYouSee)({
      dataIdentity: row.data_identity,
      isOwner: row.my_role === 'owner',
      ownerName: ownerNameOf(row),
      serviceAccountName: account?.name ?? null,
      serviceAccountActive: account?.active ?? null,
    }),
  ]
  if (fileCount !== undefined) parts.push(pluralize(fileCount, 'file'))
  return parts.join(' · ')
}

function accessOf(app: DataAppDetail | undefined): { icon: ReactNode; label: string } | null {
  if (!app) return null
  const label = whoCanOpen(app.visibility)
  if (app.visibility === 'workspace') return { icon: <Building2 aria-hidden size={ICON} />, label }
  if (app.visibility === 'shared') return { icon: <Users aria-hidden size={ICON} />, label }
  return { icon: <Lock aria-hidden size={ICON} />, label }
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

export function Property({ label, children }: { label: string; children: ReactNode }) {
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
  openHref = null,
  onClose,
  onShare,
  detailsHref = defaultDetailsHref,
  menu: extraMenu,
  facts,
}: {
  api: ApiClient
  row: DataAppRow | null
  canManage: boolean
  openHref?: string | null
  onClose: () => void
  onShare?: (row: DataAppRow) => void
  detailsHref?: (row: DataAppRow) => string
  menu?: (row: DataAppRow) => OverflowMenuItem[]
  facts?: (row: DataAppRow) => ReactNode
}) {
  const slug = row?.slug ?? ''
  const page = row ? detailsHref(row) : ''
  const settingsHref = openHref ? `${openHref}?settings=about` : page
  const deploymentsHref = openHref ? `${openHref}?ops=deployments` : `${page}#deployments`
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
  const owner = row ? ownerOf(row) : null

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
    void copyText(new URL(row.url, window.location.origin).toString(), { copied: 'Link copied' })
  }
  const menu: OverflowMenuItem[] = row
    ? [
        ...(row.url ? [{ label: 'Copy link', onSelect: copyLink }] : []),
        { label: canManage ? 'Open settings' : 'More details', href: settingsHref },
        ...(extraMenu?.(row) ?? []),
      ]
    : []

  return (
    <SidePanel open={row !== null} onOpenChange={(next) => !next && onClose()} title="App details">
      {row && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 22, paddingBottom: 24 }}>
          <div className="tw:flex tw:items-center tw:justify-end tw:gap-1">
            {onShare && canManage && hosted && (
              <Button type="button" variant="secondary" onClick={() => onShare(row)}>
                Share
              </Button>
            )}
            {row.reachable && (
              <Button asChild variant="invisible" size="icon">
                <AppLink
                  href={row.url}
                  external
                  externalMark={false}
                  aria-label={`Open ${row.name}`}
                  title="Open in a new tab"
                  className={TEXT_LINK}
                >
                  <ExternalLink aria-hidden size={ICON} />
                </AppLink>
              </Button>
            )}
            <OverflowMenu label={`More actions for ${row.name}`} items={menu} />
            <Button asChild variant="invisible" size="icon">
              <AppLink
                href={settingsHref}
                aria-label={canManage ? 'Open the settings page' : 'Open the app page'}
                title={canManage ? 'Settings page' : 'App page'}
              >
                <Maximize2 aria-hidden size={ICON} />
              </AppLink>
            </Button>
          </div>

          <div className="tw:flex tw:items-center tw:gap-3">
            <AppThumb
              name={row.name}
              slug={row.slug}
              description={row.effective_description}
              coverUrl={authorCoverUrl(row)}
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
                {canManage && hosted && <AppLink href={settingsHref}>Add one</AppLink>}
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
            <Property label="Status">{stateBadge(row)}</Property>
            {access && (
              <Property label="Access">
                {access.icon}
                {access.label}
              </Property>
            )}
            {owner && <Property label="Owner">{owner}</Property>}
            {hosted && (
              <Property label="Data and files">
                {dataAndFiles(row, app, files.data?.count)}
              </Property>
            )}
            {opens && (
              <Property label="Opens">
                {opens.total} · {pluralize(opens.people, 'person', 'people')}
              </Property>
            )}
            <Property label="Edited">
              <Timestamp value={row.updated_at} />
            </Property>
            {facts?.(row)}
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
                <AppLink className="tw:text-sm" href={deploymentsHref}>
                  All deployments and changes
                </AppLink>
              )}
            </section>
          )}

          <div style={SECTION_STYLE}>
            {openHref && (
              <Button asChild variant="primary">
                <AppLink href={openHref}>Open app</AppLink>
              </Button>
            )}
            {(!openHref || (canManage && hosted)) && (
              <Button asChild variant="secondary">
                <AppLink href={settingsHref}>
                  {canManage && hosted ? 'Open settings page' : 'Open app page'}
                </AppLink>
              </Button>
            )}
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
