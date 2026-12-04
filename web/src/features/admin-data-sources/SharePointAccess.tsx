import { Button, ButtonInline, FormGroup, Label, TextInput } from '@keboola/design'
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { useBrand } from '../../brand'
import {
  AppLink,
  DialogShell,
  FactList,
  OverflowMenu,
  SidePanelSection,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { GroupPicker } from '../data-package-builder/GroupPicker'
import type { AdminDataSourcesClient } from './api'
import {
  aclSnapshotText,
  documentPermissionRows,
  grantsLines,
  membershipOutcome,
  refreshOutcome,
  walkOutcome,
  type JobOutcome,
  permissionCheckRows,
  scopeRows,
  sharedWithText,
  type CheckRow,
} from './spAccess'
import type { DataSource, Requirement, SourceConnection } from './types'

function message(error: unknown, fallback: string): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const detail = error.detail as { message?: unknown; error?: unknown; group_ids?: unknown }
    if (detail.error === 'acl_sync_already_running') return 'An access sync is already running.'
    if (detail.error === 'invalid_group_id' && Array.isArray(detail.group_ids))
      return `Unknown group: ${detail.group_ids.map(String).join(', ')}.`
    if (detail.error === 'no_drive_found')
      return 'No drive found for this connection — add folders first.'
    if (typeof detail.message === 'string') return detail.message
    if (typeof detail.error === 'string') return detail.error
  }
  return error instanceof Error && error.message ? error.message : fallback
}

const ACCESS_POLL_MS = 30000

const pollUnlessPgOnly = (query: { state: { error: unknown } }) =>
  isPgOnlyError(query.state.error) ? false : ACCESS_POLL_MS

function isPgOnlyError(error: unknown) {
  return error instanceof ApiError && error.status === 501
}

function refreshAccess(queryClient: QueryClient, id: string) {
  return Promise.all(
    ['sp-scopes', 'sp-acl-snapshot', 'sp-access'].map((key) =>
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources', key, id] }),
    ),
  )
}

const isPgOnly = (error: unknown) => error instanceof ApiError && error.status === 501

type Dialog = 'snapshot' | 'documents' | 'map' | null

function siteGroupMap(connection: SourceConnection | undefined): Record<string, string[]> {
  const config = connection?.config
  const raw =
    config && typeof config === 'object'
      ? (config as Record<string, unknown>).acl_site_group_map
      : undefined
  if (!raw || typeof raw !== 'object') return {}
  return Object.fromEntries(
    Object.entries(raw as Record<string, unknown>).map(([name, ids]) => [
      name,
      Array.isArray(ids) ? ids.map(String) : [],
    ]),
  )
}

interface Props {
  source: DataSource
  client: AdminDataSourcesClient
  connection: SourceConnection | undefined
}

export function SharePointAccess({ source, client, connection }: Props) {
  const id = source.id
  const queryClient = useQueryClient()
  const brand = useBrand()
  const docPerms = source.file_source?.document_permissions ?? false
  const scopes = useQuery({
    queryKey: ['admin-data-sources', 'sp-scopes', id],
    queryFn: () => client.spScopes(id),
    refetchInterval: pollUnlessPgOnly,
  })
  const snapshot = useQuery({
    queryKey: ['admin-data-sources', 'sp-acl-snapshot', id],
    queryFn: () => client.spAclSnapshot(id, false),
    retry: false,
    refetchInterval: pollUnlessPgOnly,
  })
  const [dialog, setDialog] = useState<Dialog>(null)
  const [busy, setBusy] = useState(false)
  const [checks, setChecks] = useState<CheckRow[] | null>(null)

  useEffect(() => {
    setDialog(null)
    setChecks(null)
  }, [id])

  const act = (work: () => Promise<JobOutcome>, failed: string) => {
    setBusy(true)
    work()
      .then((outcome) => {
        if (outcome.queued) toast.success(outcome.text)
        else toast.info(outcome.text)
        void refreshAccess(queryClient, id)
      })
      .catch((e: unknown) => toast.error(`${failed}: ${message(e, 'request failed')}`))
      .finally(() => setBusy(false))
  }

  const checkPermissions = () => {
    setBusy(true)
    client
      .spPermissionCheck(id)
      .then((report) => {
        const rows = permissionCheckRows(report)
        setChecks(rows)
        if (rows.some((r) => r.tone === 'danger'))
          toast.warning('Some permissions are missing — see App permissions.')
        else toast.success('The app has every permission it checked.')
      })
      .catch((e: unknown) =>
        toast.error(`Permission check failed: ${message(e, 'request failed')}`),
      )
      .finally(() => setBusy(false))
  }

  const shared = sharedWithText(source)
  const snapshotValue = snapshot.data
    ? (aclSnapshotText(snapshot.data) ?? 'Not captured yet')
    : snapshot.isError
      ? isPgOnly(snapshot.error)
        ? 'Needs a Postgres backend'
        : `Couldn’t load: ${message(snapshot.error, 'unknown error')}`
      : null
  const facts: Fact[] = [
    {
      label: 'Shared with',
      value: shared.text,
      tone: shared.warn ? 'warn' : undefined,
    },
    {
      label: 'SharePoint says',
      title: `Who can see this content in SharePoint itself — informational, independent of ${brand.full} access. Only a scope already in mirrored mode derives ${brand.full} access from this; mirrored mode is retired for new scopes.`,
      value: (
        <>
          {snapshotValue}
          {snapshot.data?.capturedAt && (
            <>
              {' · captured '}
              <Timestamp value={snapshot.data.capturedAt} />
            </>
          )}
          {snapshotValue !== null && ' · '}
          <ButtonInline onClick={() => setDialog('snapshot')}>View</ButtonInline>
        </>
      ),
    },
    ...(docPerms
      ? [
          {
            label: 'Document permissions',
            title:
              'Per-document permissions read from SharePoint (ACL Sets, ACL Bindings, Membership Snapshots). In the Document model a SharePoint document is shown only when its drive is ready and its ACL Set grants the reader.',
            value: (
              <>
                {'Permission Walks, ignored entries, Membership Snapshots and readiness · '}
                <ButtonInline onClick={() => setDialog('documents')}>View</ButtonInline>
              </>
            ),
          },
        ]
      : []),
  ]

  const menu = [
    {
      label: 'Sync now',
      disabled: busy,
      onSelect: () =>
        act(
          () => client.spAclSync(id).then(() => ({ queued: true, text: 'Access sync queued.' })),
          'Sync failed',
        ),
    },
    ...(docPerms
      ? [
          {
            label: 'Read permissions now',
            disabled: busy,
            onSelect: () =>
              act(() => client.spPermissionWalk(id).then(walkOutcome), 'Permission Walk failed'),
          },
          {
            label: 'Refresh permissions now',
            disabled: busy,
            onSelect: () =>
              act(
                () => client.spPermissionRefresh(id).then(refreshOutcome),
                'Permission Refresh failed',
              ),
          },
          { label: 'Check app permissions', disabled: busy, onSelect: checkPermissions },
        ]
      : []),
  ]

  const lines = scopes.data ? grantsLines(scopes.data.items) : []

  return (
    <>
      <SidePanelSection
        title="Access"
        description={
          scopes.isPending
            ? undefined
            : scopes.isError
              ? `Couldn’t load the scopes: ${message(scopes.error, 'unknown error')}`
              : lines.length
                ? lines.join(' · ')
                : 'No confirmed scopes yet.'
        }
        end={
          <>
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabledReason={connection ? undefined : 'Connect SharePoint first.'}
              onClick={() => setDialog('map')}
            >
              Map site groups…
            </Button>
            <OverflowMenu label="More access actions" items={menu} variant="invisible" />
          </>
        }
      >
        <FactList facts={facts} layout="properties" label="Access" />
        {scopes.data && scopes.data.items.length > 0 && (
          <FactList
            layout="properties"
            label="Folders"
            facts={scopeRows(scopes.data.items).map((row) => ({
              key: row.key,
              label: row.path,
              tone: row.warn ? 'warn' : undefined,
              value: (
                <>
                  {row.collection ? (
                    <AppLink href={`/library/${encodeURIComponent(row.collection.slug)}`}>
                      {row.collection.name}
                    </AppLink>
                  ) : (
                    'No collection yet'
                  )}
                  {[row.access, row.since, row.anonymization]
                    .filter(Boolean)
                    .map((part) => ` · ${part}`)
                    .join('')}
                  {' · '}
                  <AppLink
                    href={`/admin/data-sources?source=${encodeURIComponent(id)}&sharepoint=${encodeURIComponent(id)}&sp=share`}
                  >
                    Share
                  </AppLink>
                </>
              ),
            }))}
          />
        )}
        {checks && (
          <FactList
            layout="properties"
            label="App permissions"
            facts={checks.map((c) => ({
              key: c.key,
              label: c.label,
              value: c.value,
              tone: c.tone,
            }))}
          />
        )}
      </SidePanelSection>

      {dialog === 'snapshot' && (
        <SnapshotDialog client={client} connectionId={id} onClose={() => setDialog(null)} />
      )}
      {dialog === 'documents' && (
        <DocumentsDialog client={client} connectionId={id} onClose={() => setDialog(null)} />
      )}
      {dialog === 'map' && (
        <SiteGroupMapDialog
          client={client}
          connectionId={id}
          initial={siteGroupMap(connection)}
          onClose={() => setDialog(null)}
          onSaved={() =>
            void queryClient.invalidateQueries({ queryKey: ['admin-source-connection', id] })
          }
        />
      )}
    </>
  )
}

function CloseActions({ onClose }: { onClose: () => void }) {
  return (
    <Button type="button" variant="invisible" onClick={onClose}>
      Close
    </Button>
  )
}

function SnapshotDialog({
  client,
  connectionId,
  onClose,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  onClose: () => void
}) {
  const query = useQuery({
    queryKey: ['admin-data-sources', 'sp-acl-snapshot', connectionId, 'scopes'],
    queryFn: () => client.spAclSnapshot(connectionId, true),
    retry: false,
  })
  return (
    <DialogShell
      open
      size="large"
      title="SharePoint says"
      onDismiss={onClose}
      actions={<CloseActions onClose={onClose} />}
    >
      {query.data ? (
        query.data.scopes.length ? (
          <FactList
            layout="properties"
            label="Captured permissions"
            facts={query.data.scopes.map((s) => ({
              key: s.key,
              label: s.path,
              value: s.principals.length
                ? s.principals.map((p) => `${p.display_name} (${p.principal_kind})`).join(', ')
                : 'no principals',
            }))}
          />
        ) : (
          <StateView
            state="empty"
            message="No permissions captured yet — the next access sync (every few hours) captures them."
          />
        )
      ) : (
        <StateView
          state={query.isError ? 'failed' : 'loading'}
          message={
            query.isError
              ? isPgOnly(query.error)
                ? 'SharePoint permissions metadata needs a Postgres backend.'
                : `Couldn’t load permissions — ${message(query.error, 'unknown error')}.`
              : 'Loading permissions…'
          }
        />
      )}
    </DialogShell>
  )
}

function DocumentsDialog({
  client,
  connectionId,
  onClose,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  onClose: () => void
}) {
  const [busy, setBusy] = useState(false)
  const query = useQuery({
    queryKey: ['admin-data-sources', 'sp-access', connectionId],
    queryFn: () => client.spAccessStatus(connectionId),
    retry: false,
    refetchInterval: pollUnlessPgOnly,
  })
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const refreshMemberships = () => {
    setBusy(true)
    setError(null)
    client
      .spMembershipRefresh(connectionId)
      .then((r) => {
        const outcome = membershipOutcome(r)
        if (outcome.queued) toast.success(outcome.text)
        else toast.info(outcome.text)
        void refreshAccess(queryClient, connectionId)
      })
      .catch((e: unknown) => setError(`Membership refresh failed: ${message(e, 'request failed')}`))
      .finally(() => setBusy(false))
  }
  return (
    <DialogShell
      open
      size="large"
      title="Document permissions"
      onDismiss={onClose}
      error={error ?? undefined}
      actions={
        <>
          <CloseActions onClose={onClose} />
          <Button type="button" variant="secondary" disabled={busy} onClick={refreshMemberships}>
            {busy ? 'Queuing…' : 'Refresh memberships now'}
          </Button>
        </>
      }
    >
      {query.data ? (
        <FactList
          layout="properties"
          label="Document permissions"
          facts={documentPermissionRows(query.data).map((row) => ({
            key: row.key,
            label: row.label,
            value: row.value,
            tone: row.tone,
          }))}
        />
      ) : (
        <StateView
          state={query.isError ? 'failed' : 'loading'}
          message={
            query.isError
              ? isPgOnly(query.error)
                ? 'Document permissions need a Postgres backend.'
                : `Couldn’t load document permissions — ${message(query.error, 'unknown error')}.`
              : 'Loading document permissions…'
          }
        />
      )}
    </DialogShell>
  )
}

function SiteGroupMapDialog({
  client,
  connectionId,
  initial,
  onClose,
  onSaved,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  initial: Record<string, string[]>
  onClose: () => void
  onSaved: () => void
}) {
  const brand = useBrand()
  const groups = useQuery({ queryKey: ['admin-data-sources', 'groups'], queryFn: client.groups })
  const [map, setMap] = useState<Record<string, string[]>>(initial)
  const [newName, setNewName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const names = Object.keys(map)

  const add = () => {
    const name = newName.trim()
    if (!name) return
    if (name in map) {
      setError(`“${name}” is already in the list.`)
      return
    }
    setMap({ ...map, [name]: [] })
    setNewName('')
    setError(null)
  }

  const save = () => {
    const mapping = Object.fromEntries(Object.entries(map).filter(([, ids]) => ids.length > 0))
    setBusy(true)
    client
      .spSetSiteGroupMap(connectionId, mapping)
      .then(() => {
        toast.success('Site group mapping saved.')
        onSaved()
        onClose()
      })
      .catch((e: unknown) =>
        setError(`Could not save the mapping: ${message(e, 'request failed')}`),
      )
      .finally(() => setBusy(false))
  }

  return (
    <DialogShell
      open
      size="large"
      title="Map site groups"
      onDismiss={onClose}
      error={error ?? undefined}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={busy}
            disabledReason={groups.data ? undefined : 'Waiting for the group list to load.'}
            onClick={save}
          >
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <p>
        Give the people in a SharePoint site group access through {brand.full} groups. A site group
        with no group ticked is unmapped when you save.
      </p>
      {!groups.data ? (
        <StateView
          state={groups.isError ? 'failed' : 'loading'}
          message={
            groups.isError
              ? `Failed to load groups: ${message(groups.error, 'unknown error')}`
              : 'Loading groups…'
          }
        />
      ) : (
        names.map((name) => (
          <FormGroup key={name}>
            <Label>
              {name}
              {' · '}
              <ButtonInline
                onClick={() => {
                  const next = { ...map }
                  delete next[name]
                  setMap(next)
                }}
              >
                Remove
              </ButtonInline>
            </Label>
            <GroupPicker
              groups={groups.data}
              chosen={Object.fromEntries(
                (map[name] ?? []).map((g) => [g, 'available' as Requirement]),
              )}
              disabled={busy}
              tiered={false}
              subject={`site group “${name}”`}
              onChange={(chosen) => setMap({ ...map, [name]: Object.keys(chosen) })}
            />
          </FormGroup>
        ))
      )}
      <FormGroup>
        <Label htmlFor="sp-map-new">Add a site group</Label>
        <TextInput
          id="sp-map-new"
          value={newName}
          onValueChange={setNewName}
          placeholder="Site group name (exact, e.g. Members)"
          autoComplete="off"
        />
        <ButtonInline onClick={add}>Add</ButtonInline>
      </FormGroup>
    </DialogShell>
  )
}
