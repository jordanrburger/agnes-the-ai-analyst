import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, IndexPage, SidePanel } from '../../patterns'
import { marketplacesApi } from '../../features/marketplaces/api'
import { CreateSheetBody } from '../../features/marketplaces/CreateSheet'
import { EditSheetBody } from '../../features/marketplaces/EditSheet'
import { DetailsSheetBody } from '../../features/marketplaces/DetailsSheet'
import { FormatGuideLink } from '../../features/marketplaces/HeaderLinks'
import { countUngrantedPlugins, UngrantedNote } from '../../features/marketplaces/ungranted'
import { SyncResultBody } from '../../features/marketplaces/SyncResult'
import {
  DeleteConfirmBody,
  PluginToggleConfirmBody,
} from '../../features/marketplaces/ConfirmBodies'
import {
  MARKETPLACE_COLUMNS,
  marketplaceRowActions,
  matchesFilter,
} from '../../features/marketplaces/columns'
import type {
  CreateMarketplaceRequest,
  Marketplace,
  MarketplaceSyncResult,
  Plugin,
  UpdateMarketplaceRequest,
} from '../../features/marketplaces/types'
import { ApiError } from '../../api/errors'

const QUERY_KEY = ['marketplaces'] as const
const pluginsQueryKey = (id: string) => ['marketplaces', id, 'plugins'] as const

const syncTarget = (id: string) => 'sync:' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

interface SyncResultState {
  target: string
  ok: boolean
  text: string
}

interface PluginToggleState {
  marketplaceId: string
  plugin: Plugin
}

export const Route = createFileRoute('/admin/marketplaces')({
  component: MarketplacesRoute,
})

function MarketplacesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => marketplacesApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()

  const [filter, setFilter] = useState('')
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<Marketplace | null>(null)
  const [detailsFor, setDetailsFor] = useState<Marketplace | null>(null)
  const [deleting, setDeleting] = useState<Marketplace | null>(null)
  const [purge, setPurge] = useState(true)
  const [syncResult, setSyncResult] = useState<SyncResultState | null>(null)
  const [pluginToggle, setPluginToggle] = useState<PluginToggleState | null>(null)
  const [revokeGrants, setRevokeGrants] = useState(false)
  const [writing, setWriting] = useState<readonly string[]>([])
  const [reachBusyPlugin, setReachBusyPlugin] = useState<string | null>(null)

  const beginWrite = useCallback((target: string) => setWriting((c) => [...c, target]), [])
  const endWrite = useCallback((target: string) => setWriting((c) => without(c, target)), [])

  const marketplaces = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })

  useEffect(() => {
    if (marketplaces.error)
      toast('Failed to load marketplaces: ' + marketplaces.error.message, 'error')
  }, [marketplaces.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const plugins = useQuery({
    queryKey: detailsFor ? pluginsQueryKey(detailsFor.id) : ['marketplaces', 'none', 'plugins'],
    queryFn: () => client.plugins(detailsFor!.id),
    enabled: detailsFor !== null,
  })

  const create = useMutation({
    mutationFn: (payload: CreateMarketplaceRequest) => client.create(payload),
    onSuccess: () => {
      toast('Marketplace registered', 'success')
      setCreating(false)
      return invalidate()
    },
    onError: (e: ApiError) => toast('Register failed: ' + e.message, 'error'),
  })

  const update = useMutation({
    mutationFn: (payload: UpdateMarketplaceRequest) => client.update(editing!.id, payload),
    onSuccess: () => {
      toast('Marketplace updated', 'success')
      setEditing(null)
      return invalidate()
    },
    onError: (e: ApiError) => toast('Save failed: ' + e.message, 'error'),
  })

  const remove = useMutation({
    mutationFn: () => client.remove(deleting!.id, purge),
    onSuccess: () => {
      toast('Marketplace deleted', 'success')
      setDeleting(null)
      return invalidate()
    },
    onError: (e: ApiError) => toast('Delete failed: ' + e.message, 'error'),
  })

  const sync = useMutation({
    onMutate: (m: Marketplace) => beginWrite(syncTarget(m.id)),
    onSettled: (_r, _e, m: Marketplace) => endWrite(syncTarget(m.id)),
    mutationFn: (m: Marketplace) => client.sync(m.id),
    onSuccess: (result: MarketplaceSyncResult, m: Marketplace) => {
      const zeroPlugins = result.plugin_count === 0
      const lines = [
        `action: ${result.action}`,
        `commit: ${result.commit}`,
        `path:   ${result.path}`,
      ]
      if (result.plugin_count != null) lines.push(`plugins: ${result.plugin_count}`)
      if (zeroPlugins) {
        lines.push(
          '',
          'Cloned, but no .claude-plugin/marketplace.json was found at the',
          'repo root, so this repo is not a Claude Code marketplace. Check the',
          'URL and the branch.',
        )
      }
      setSyncResult({ target: m.name || m.id, ok: !zeroPlugins, text: lines.join('\n') })
      toast(
        zeroPlugins ? 'Cloned, but no plugins found' : 'Sync OK',
        zeroPlugins ? 'error' : 'success',
      )
      return invalidate()
    },
    onError: (e: ApiError, m: Marketplace) => {
      setSyncResult({ target: m.name || m.id, ok: false, text: e.message || 'Sync failed' })
      toast('Sync failed', 'error')
    },
  })

  const toggleReach = useMutation({
    onMutate: ({ plugin }: PluginToggleState) => setReachBusyPlugin(plugin.name),
    onSettled: () => setReachBusyPlugin(null),
    mutationFn: ({ marketplaceId, plugin }: PluginToggleState) =>
      plugin.admin_disabled
        ? client.enable(marketplaceId, plugin.name)
        : client.disable(marketplaceId, plugin.name, revokeGrants),
    onSuccess: (result, { marketplaceId, plugin: p }: PluginToggleState) => {
      const revoked = result.revoked_grants || 0
      const message = p.admin_disabled
        ? `Enabled ${p.name}`
        : revoked
          ? `Disabled ${p.name} — revoked ${revoked} grant${revoked === 1 ? '' : 's'}`
          : `Disabled ${p.name}`
      toast(message, 'success')
      setPluginToggle(null)
      setRevokeGrants(false)
      queryClient.invalidateQueries({ queryKey: pluginsQueryKey(marketplaceId) })
      return invalidate()
    },
    onError: (e: ApiError) => toast('Update failed: ' + e.message, 'error'),
  })

  const marketplaceIds = (marketplaces.data ?? []).map((m) => m.id)
  const pluginLists = useQueries({
    queries: marketplaceIds.map((id) => ({
      queryKey: pluginsQueryKey(id),
      queryFn: () => client.plugins(id),
    })),
  })
  const pluginGrants = useQuery({
    queryKey: ['marketplaces', 'plugin-grants'],
    queryFn: client.pluginGrants,
    enabled: marketplaceIds.length > 0,
  })
  const everyListLoaded = pluginLists.every((q) => q.data !== undefined)
  const ungranted =
    pluginGrants.data !== undefined && everyListLoaded
      ? countUngrantedPlugins(
          marketplaceIds.map((id, i) => ({
            marketplaceId: id,
            plugins: pluginLists[i]?.data ?? [],
          })),
          pluginGrants.data,
        )
      : 0

  return (
    <IndexPage
      notice={<UngrantedNote count={ungranted} />}
      header={{
        eyebrow: 'Agent Experience',
        title: 'Marketplaces',
        subtitle:
          'Admin-managed git repos cloned nightly. Synced plugins surface in the Claude Code marketplace feed.',
        actions: <FormatGuideLink />,
      }}
      query={{
        data: marketplaces.data,
        isPending: marketplaces.isPending,
        isError: marketplaces.isError,
        error: marketplaces.error,
      }}
      search={{
        label: 'Filter by slug, name, or URL',
        placeholder: 'Filter by slug, name, or URL…',
        value: filter,
        onChange: setFilter,
        matches: matchesFilter,
      }}
      primaryAction={{ label: '+ Add marketplace', onClick: () => setCreating(true) }}
      body={{
        columns: MARKETPLACE_COLUMNS,
        rowKey: (m) => m.id,
        rowActions: (m) =>
          marketplaceRowActions(
            m,
            (mm) => sync.mutate(mm),
            (mm) => setDetailsFor(mm),
            (mm) => setEditing(mm),
            (mm) => {
              setDeleting(mm)
              setPurge(true)
            },
            writing.includes(syncTarget(m.id)),
          ),
        pinnedActions: true,
        messages: {
          loading: 'Loading marketplaces…',
          empty: (
            <>
              <strong>No marketplaces registered</strong>
              <br />
              Click Add marketplace to register the first git repo. They are cloned to{' '}
              <code>$DATA_DIR/marketplaces/&lt;slug&gt;/</code> every night at 03:00 UTC and can be
              re-synced manually.
            </>
          ),
          nothingFound: `No matches for "${filter}"`,
          failed: marketplaces.error ? 'Failed to load: ' + marketplaces.error.message : undefined,
        },
      }}
    >
      <SidePanel open={creating} onOpenChange={setCreating} title="Add marketplace">
        <CreateSheetBody
          submitting={create.isPending}
          onSubmit={(payload) => create.mutate(payload)}
          onValidationError={(m) => toast(m, 'error')}
        />
      </SidePanel>

      <SidePanel
        open={editing !== null}
        onOpenChange={(open) => !open && setEditing(null)}
        title="Edit marketplace"
        subtitle={editing?.id}
      >
        {editing && (
          <EditSheetBody
            marketplace={editing}
            submitting={update.isPending}
            onSubmit={(payload) => update.mutate(payload)}
            onValidationError={(m) => toast(m, 'error')}
          />
        )}
      </SidePanel>

      <SidePanel
        open={detailsFor !== null}
        onOpenChange={(open) => {
          if (open) return
          setDetailsFor(null)
          setPluginToggle(null)
          setRevokeGrants(false)
        }}
        title="Marketplace details"
        subtitle={detailsFor?.name || detailsFor?.id}
      >
        {detailsFor && (
          <DetailsSheetBody
            marketplace={detailsFor}
            plugins={plugins.data}
            loading={plugins.isPending}
            error={plugins.isError ? (plugins.error as Error).message : null}
            reachBusyPlugin={reachBusyPlugin}
            onRequestToggle={(p) => setPluginToggle({ marketplaceId: detailsFor.id, plugin: p })}
          />
        )}

        <ConfirmAction
          open={pluginToggle !== null}
          title={pluginToggle?.plugin.admin_disabled ? 'Enable plugin?' : 'Disable plugin?'}
          body={
            pluginToggle && (
              <PluginToggleConfirmBody
                plugin={pluginToggle.plugin}
                revokeGrants={revokeGrants}
                onRevokeGrantsChange={setRevokeGrants}
              />
            )
          }
          confirmLabel={pluginToggle?.plugin.admin_disabled ? 'Enable plugin' : 'Disable plugin'}
          tone={pluginToggle?.plugin.admin_disabled ? 'primary' : 'danger'}
          busy={toggleReach.isPending}
          onCancel={() => {
            setPluginToggle(null)
            setRevokeGrants(false)
          }}
          onConfirm={() => pluginToggle && toggleReach.mutate(pluginToggle)}
        />
      </SidePanel>

      <SidePanel
        open={syncResult !== null}
        onOpenChange={(open) => !open && setSyncResult(null)}
        title="Sync result"
        subtitle={syncResult?.target}
      >
        {syncResult && <SyncResultBody ok={syncResult.ok} text={syncResult.text} />}
      </SidePanel>

      <ConfirmAction
        open={deleting !== null}
        title="Delete marketplace?"
        body={
          deleting && (
            <DeleteConfirmBody marketplace={deleting} purge={purge} onPurgeChange={setPurge} />
          )
        }
        confirmLabel="Delete"
        tone="danger"
        busy={remove.isPending}
        onCancel={() => setDeleting(null)}
        onConfirm={() => remove.mutate()}
      />

      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
