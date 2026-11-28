import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { sectionTabsFor } from '../../bootstrap'
import { toast } from '../../patterns/toast'
import { ConfirmAction, IndexPage, pluralize, SectionTabs } from '../../patterns'
import { CreateSourcePanel } from '../../features/semantic-sources/CreateSourcePanel'
import { EditSourcePanel } from '../../features/semantic-sources/EditSourcePanel'
import { SourceTokenPanel } from '../../features/semantic-sources/SourceTokenPanel'
import { semanticSourcesApi } from '../../features/semantic-sources/api'
import {
  SEMANTIC_SOURCE_COLUMNS,
  searchText,
  semanticSourceRowActions,
} from '../../features/semantic-sources/columns'
import type {
  CreateSemanticSourceRequest,
  SemanticSource,
  UpdateSemanticSourceRequest,
} from '../../features/semantic-sources/types'
import { humanError } from '../../api/errorMessages'
import { useUrlSearchTerm } from '../../patterns/listState'

const SUBTITLE = (
  <>
    Where semantic-layer documents come from — a git repo, an upload, or a data-source
    connection&rsquo;s own native models (Keboola Metastore, Snowflake semantic views, Databricks
    Unity Catalog metric views). Each source can be synced independently; see the imported result at{' '}
    <AppLink href="/semantic-layer">Semantic models</AppLink>.
  </>
)

const QUERY_KEY = ['semantic-sources'] as const

const syncTarget = (id: string) => 'sync:' + id
const toggleTarget = (id: string) => 'toggle:' + id
const deleteTarget = (id: string) => 'delete:' + id
const tokenTarget = (id: string) => 'token:' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

export const Route = createFileRoute('/admin/semantic-sources')({
  component: SemanticSourcesRoute,
})

function SemanticSourcesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => semanticSourcesApi(api), [api])
  const queryClient = useQueryClient()
  const [deleting, setDeleting] = useState<SemanticSource | null>(null)
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<SemanticSource | null>(null)
  const [tokenFor, setTokenFor] = useState<SemanticSource | null>(null)
  const [removingToken, setRemovingToken] = useState<SemanticSource | null>(null)
  const vaultToken = bootstrap.switches?.semantic_source_vault_token === true
  const powerbiImport = bootstrap.switches?.semantic_ossie_0_3 === true
  const { term: filter, setTerm: setFilter } = useUrlSearchTerm()
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = useCallback((target: string) => {
    setWriting((current) => [...current, target])
  }, [])
  const endWrite = useCallback((target: string) => {
    setWriting((current) => without(current, target))
  }, [])

  const sources = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })

  useEffect(() => {
    if (sources.error) toast('Failed to load sources: ' + humanError(sources.error), 'error')
  }, [sources.error])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const create = useMutation({
    mutationFn: async ({ body, token }: { body: CreateSemanticSourceRequest; token?: string }) => {
      const created = await client.create(body)
      if (!token) return { created, tokenError: null }
      try {
        await client.setSecret(created.id, token)
        return { created, tokenError: null }
      } catch (e) {
        return { created, tokenError: e as Error }
      }
    },
    onSuccess: ({ tokenError }) => {
      if (tokenError) {
        toast(
          'Semantic source added, but the token was not saved: ' +
            humanError(tokenError) +
            '. Use Set token on its row to try again.',
          'error',
        )
      } else {
        toast('Semantic source added', 'success')
      }
      setCreating(false)
      return invalidate()
    },
    onError: (e: Error) => toast('Add failed: ' + humanError(e), 'error'),
  })

  const saveToken = useMutation({
    onMutate: (v: { id: string; token: string }) => beginWrite(tokenTarget(v.id)),
    onSettled: (_result, _error, v) => endWrite(tokenTarget(v.id)),
    mutationFn: (v: { id: string; token: string }) => client.setSecret(v.id, v.token),
    onSuccess: () => {
      toast('Access token stored', 'success')
      setTokenFor(null)
      return invalidate()
    },
    onError: (e: Error) => toast('Could not store the token: ' + humanError(e), 'error'),
  })

  const removeToken = useMutation({
    onMutate: (id: string) => beginWrite(tokenTarget(id)),
    onSettled: (_result, _error, id) => endWrite(tokenTarget(id)),
    mutationFn: (id: string) => client.clearSecret(id),
    onSuccess: () => {
      toast('Access token removed', 'success')
      setRemovingToken(null)
      setTokenFor(null)
      return invalidate()
    },
    onError: (e: Error) => {
      toast('Could not remove the token: ' + humanError(e), 'error')
      setRemovingToken(null)
    },
  })

  const toggle = useMutation({
    onMutate: (s: SemanticSource) => beginWrite(toggleTarget(s.id)),
    onSettled: (_result, _error, s: SemanticSource) => endWrite(toggleTarget(s.id)),
    mutationFn: (s: SemanticSource) => client.update(s.id, { enabled: !(s.enabled !== false) }),
    onSuccess: (_result, s: SemanticSource) => {
      toast(s.enabled !== false ? 'Source disabled' : 'Source enabled', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Update failed: ' + humanError(e), 'error'),
  })

  const sync = useMutation({
    onMutate: (s: SemanticSource) => beginWrite(syncTarget(s.id)),
    onSettled: (_result, _error, s: SemanticSource) => endWrite(syncTarget(s.id)),
    mutationFn: (s: SemanticSource) => client.sync(s.id),
    onSuccess: (report) => {
      const invalidCount = (report.invalid || []).length
      const parts = [
        `written ${report.models_written ?? 0}`,
        `unchanged ${report.models_unchanged ?? 0}`,
        report.models_detached
          ? `kept your edited version of ${pluralize(report.models_detached, 'model')}`
          : '',
        (report.models_pruned || []).length ? `removed ${(report.models_pruned || []).length}` : '',
        (report.models_skipped || []).length
          ? `left out ${(report.models_skipped || []).length}`
          : '',
        invalidCount ? `${invalidCount} invalid` : '',
      ].filter(Boolean)
      toast(`Synced — ${parts.join(', ')}`, invalidCount ? 'error' : 'success')
      return invalidate()
    },
    onError: (e: Error) => {
      toast('Sync failed: ' + humanError(e), 'error')
      return invalidate()
    },
  })

  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: UpdateSemanticSourceRequest }) =>
      client.update(id, body),
    onSuccess: (_result, { id }) => {
      toast('Source saved. The next sync applies its model choices.', 'success')
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['semantic-source-preview', id] })
      return invalidate()
    },
    onError: (e: Error) => toast('Could not save the source: ' + humanError(e), 'error'),
  })

  const remove = useMutation({
    onMutate: (id: string) => beginWrite(deleteTarget(id)),
    onSettled: (_result, _error, id: string) => endWrite(deleteTarget(id)),
    mutationFn: (id: string) => client.remove(id),
    onSuccess: (_result, id) => {
      toast('Semantic source deleted', 'success')
      setDeleting((current) => (current?.id === id ? null : current))
      return invalidate()
    },
    onError: (e: Error) => toast('Delete failed: ' + humanError(e), 'error'),
  })

  const closeConfirm = useCallback(() => setDeleting(null), [])
  const deletingThisSource = deleting !== null && writing.includes(deleteTarget(deleting.id))

  return (
    <IndexPage
      header={{
        title: 'Data',
        subtitle: SUBTITLE,
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/semantic-sources')} />}
      query={{
        data: sources.data,
        isPending: sources.isPending,
        isError: sources.isError,
        error: sources.error,
      }}
      search={{
        label: 'Filter sources',
        placeholder: 'Filter sources…',
        value: filter,
        onChange: setFilter,
        searchText,
      }}
      primaryAction={{ label: '+ Add semantic source', onClick: () => setCreating(true) }}
      body={{
        columns: SEMANTIC_SOURCE_COLUMNS,
        rowKey: (s) => s.id,
        rowActions: (s) =>
          semanticSourceRowActions(
            s,
            sync.mutate,
            toggle.mutate,
            setDeleting,
            writing.includes(syncTarget(s.id)),
            writing.includes(toggleTarget(s.id)),
            vaultToken ? setTokenFor : undefined,
            setEditing,
          ),
        pinnedActions: true,
        messages: {
          loading: 'Loading semantic sources…',
          nothingFound: 'No semantic source matches this filter.',
          empty: (
            <>
              <div>
                <strong>No semantic sources registered</strong>
              </div>
              <div>
                Click <strong>Add semantic source</strong> to pull semantic-layer documents from a
                git repo, an upload, or a data-source connection (Snowflake, Databricks, Keboola).
              </div>
            </>
          ),
          failed: sources.error ? 'Failed to load: ' + sources.error.message : undefined,
        },
      }}
    >
      <CreateSourcePanel
        open={creating}
        onOpenChange={setCreating}
        busy={create.isPending}
        vaultToken={vaultToken}
        powerbiImport={powerbiImport}
        onSubmit={(body, token) => create.mutate({ body, token })}
        onValidationError={(message) => toast(message, 'error')}
        loadPreview={client.preview}
      />
      <EditSourcePanel
        source={editing}
        saving={update.isPending}
        loadPreview={client.preview}
        onClose={() => setEditing(null)}
        onSave={(id, body) => update.mutate({ id, body })}
      />
      <SourceTokenPanel
        source={tokenFor}
        busy={tokenFor !== null && writing.includes(tokenTarget(tokenFor.id))}
        saving={saveToken.isPending}
        onClose={() => setTokenFor(null)}
        onSave={(token) => tokenFor && saveToken.mutate({ id: tokenFor.id, token })}
        onRemove={() => setRemovingToken(tokenFor)}
      />
      <ConfirmAction
        open={removingToken !== null}
        title="Remove the access token?"
        body={
          removingToken
            ? `Private-repository sync for "${removingToken.name || removingToken.id}" stops working until a new token is set.`
            : undefined
        }
        confirmLabel="Remove token"
        busyLabel="Removing…"
        busy={removeToken.isPending}
        onCancel={() => setRemovingToken(null)}
        onConfirm={() => removingToken && removeToken.mutate(removingToken.id)}
      />
      <ConfirmAction
        open={deleting !== null}
        title="Delete semantic source?"
        body={
          deleting
            ? `Remove "${deleting.name || deleting.id}"? Models it previously imported are pruned on the next sync of any source.`
            : undefined
        }
        confirmLabel="Delete"
        busy={deletingThisSource}
        onCancel={closeConfirm}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </IndexPage>
  )
}
