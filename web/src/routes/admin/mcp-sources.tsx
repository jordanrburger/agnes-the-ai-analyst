import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, IndexPage } from '../../patterns'
import { mcpSourcesApi } from '../../features/mcp-sources/api'
import {
  MCP_SOURCE_COLUMNS,
  matchesFilter,
  mcpSourceRowActions,
} from '../../features/mcp-sources/columns'
import type { MCPSource } from '../../features/mcp-sources/types'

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

export const Route = createFileRoute('/admin/mcp-sources')({
  component: MCPSourcesRoute,
})

function MCPSourcesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => mcpSourcesApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [filter, setFilter] = useState('')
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
    if (sources.error) toast('Failed to load sources: ' + sources.error.message, 'error')
  }, [sources.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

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
    onError: (e: Error) => toast('Update failed: ' + e.message, 'error'),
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
    onError: (e: Error) => toast('Delete failed: ' + e.message, 'error'),
  })

  const closeConfirm = useCallback(() => setDeleting(null), [])
  const deletingThisSource = deleting !== null && writing.includes(deleteTarget(deleting.id))

  return (
    <IndexPage
      header={{
        eyebrow: 'Agent Experience',
        title: 'MCP sources',
        subtitle: SUBTITLE_PREFIX + (bootstrap.instance.brand || 'Agnes') + SUBTITLE_SUFFIX,
      }}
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
        matches: matchesFilter,
      }}
      primaryAction={{ label: '+ Add MCP source', href: '/admin/mcp-sources/new?from=admin' }}
      body={{
        columns: MCP_SOURCE_COLUMNS,
        rowKey: (s) => s.id,
        rowActions: (s) =>
          mcpSourceRowActions(s, toggle.mutate, setDeleting, writing.includes(toggleTarget(s.id))),
        pinnedActions: true,
        messages: {
          loading: 'Loading MCP sources…',
          empty: (
            <>
              <div className="big">No MCP sources registered</div>
              <div>
                <a href="/admin/mcp-sources/new?from=admin">Add an MCP source</a> to connect your
                first server.
              </div>
            </>
          ),
          nothingFound: `No matches for "${filter}"`,
          failed: sources.error ? 'Failed to load: ' + sources.error.message : undefined,
        },
      }}
    >
      <ConfirmAction
        open={deleting !== null}
        title="Delete MCP source?"
        body={
          deleting
            ? `Remove "${deleting.name || deleting.id}" and all its registered tools?`
            : undefined
        }
        confirmLabel="Delete"
        busy={deletingThisSource}
        onCancel={closeConfirm}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
