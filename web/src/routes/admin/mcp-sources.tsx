import { createFileRoute, useRouter } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { ConfirmAction, IndexPage, Note } from '../../patterns'
import { mcpSourcesApi } from '../../features/mcp-sources/api'
import { CATALOG_QUERY_KEY, CatalogPanel } from '../../features/mcp-sources/CatalogPanel'
import { sourceLabel } from '../../features/mcp-sources/displayName'
import { duplicateNames } from '../../features/mcp-sources/duplicates'
import { emptyMessage } from '../../features/mcp-sources/EmptyMessage'
import {
  MCP_SOURCE_COLUMNS,
  searchText,
  mcpSourceRowActions,
} from '../../features/mcp-sources/columns'
import type { MCPSource } from '../../features/mcp-sources/types'
import { humanError } from '../../api/errorMessages'
import { listSearch, useUrlSearchTerm } from '../../patterns/listState'
import { searchFlag } from '../../searchParams'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

const SUBTITLE_PREFIX = 'Inbound Model Context Protocol servers '
const SUBTITLE_SUFFIX =
  ' connects to. Discovered tools can be materialized into the table registry or exposed as passthrough lookups.'

const QUERY_KEY = ['mcp-sources'] as const

const toggleTarget = (id: string) => 'toggle:' + id
const deleteTarget = (id: string) => 'delete:' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

interface McpSourcesSearch {
  add?: 1
  q?: string
}

function validateSearch(raw: Record<string, unknown>): McpSourcesSearch {
  return {
    ...listSearch(raw),
    ...(searchFlag(raw.add) ? { add: 1 } : {}),
  }
}

export const Route = createFileRoute('/admin/mcp-sources')({
  validateSearch,
  component: MCPSourcesRoute,
})

function MCPSourcesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => mcpSourcesApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const router = useRouter()
  const openedInApp = useRef(false)
  const connecting = validateSearch(useValidatedSearch(Route)).add === 1
  const { term: filter, setTerm: setFilter } = useUrlSearchTerm()
  const [deleting, setDeleting] = useState<MCPSource | null>(null)
  // One entry per write in flight, so a second row's toggle or delete is not
  // guarded by the first's — React Query's own `isPending` reports only the
  // most recent mutation call, which would disable the wrong row's button.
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
  const refreshAfterConnect = () =>
    Promise.all([invalidate(), queryClient.invalidateQueries({ queryKey: CATALOG_QUERY_KEY })])
  const openCatalog = useCallback(() => {
    openedInApp.current = true
    void navigate({ resetScroll: false, search: (prev) => ({ q: prev.q, add: 1 }) })
  }, [navigate])
  const closeCatalog = useCallback(() => {
    if (openedInApp.current) {
      openedInApp.current = false
      router.history.back()
      return
    }
    void navigate({ resetScroll: false, search: (prev) => ({ q: prev.q }), replace: true })
  }, [navigate, router])
  const duplicates = duplicateNames(sources.data)
  const brand = brandNames(bootstrap.instance).full

  const toggle = useMutation({
    onMutate: (s: MCPSource) => beginWrite(toggleTarget(s.id)),
    onSettled: (_result, _error, s: MCPSource) => endWrite(toggleTarget(s.id)),
    mutationFn: (s: MCPSource) => client.update(s.id, { enabled: !s.enabled }),
    // Returning the refetch keeps the mutation pending until the row shows the new status, so
    // the button stays disabled and a second click cannot resubmit the status it already wrote.
    onSuccess: (_result, s: MCPSource) => {
      toast(s.enabled ? 'Source disabled' : 'Source enabled', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Update failed: ' + humanError(e), 'error'),
  })

  const remove = useMutation({
    onMutate: (id: string) => beginWrite(deleteTarget(id)),
    onSettled: (_result, _error, id: string) => endWrite(deleteTarget(id)),
    mutationFn: (id: string) => client.remove(id),
    onSuccess: (_result, id) => {
      toast('MCP source deleted', 'success')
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
        eyebrow: 'Agent experience',
        title: 'MCP sources',
        subtitle: SUBTITLE_PREFIX + brand + SUBTITLE_SUFFIX,
      }}
      notice={
        duplicates.length > 0 ? (
          <Note tone="warn">
            {duplicates.length} sources point at the same endpoint as another (
            {duplicates.join(', ')}
            ). Nothing is merged or deleted automatically. Keep the one that's set up and delete the
            other.
          </Note>
        ) : undefined
      }
      query={{
        data: sources.data,
        isPending: sources.isPending,
        isError: sources.isError,
        error: sources.error,
      }}
      search={{
        label: 'Filter by name, transport, or URL',
        placeholder: 'Filter by name, transport, or URL…',
        value: filter,
        onChange: setFilter,
        searchText,
      }}
      primaryAction={
        sources.isPending || sources.data?.length === 0
          ? undefined
          : { label: '+ Connect an MCP server', onClick: openCatalog }
      }
      body={{
        columns: MCP_SOURCE_COLUMNS,
        rowKey: (s) => s.id,
        rowActions: (s) =>
          mcpSourceRowActions(s, toggle.mutate, setDeleting, writing.includes(toggleTarget(s.id))),
        pinnedActions: true,
        messages: {
          loading: 'Loading MCP sources…',
          empty: emptyMessage(openCatalog),
          nothingFound: `No matches for "${filter}"`,
          failed: sources.error ? 'Failed to load: ' + sources.error.message : undefined,
        },
      }}
    >
      <ConfirmAction
        open={deleting !== null}
        title="Delete MCP source?"
        body={
          deleting ? `Remove "${sourceLabel(deleting)}" and all its registered tools?` : undefined
        }
        confirmLabel="Delete"
        busy={deletingThisSource}
        onCancel={closeConfirm}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
      <CatalogPanel
        open={connecting}
        onClose={closeCatalog}
        client={client}
        brand={brand}
        sources={sources.data}
        notify={toast}
        onChanged={refreshAfterConnect}
      />
    </IndexPage>
  )
}
