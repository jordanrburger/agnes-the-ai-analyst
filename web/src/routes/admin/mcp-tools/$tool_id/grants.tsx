import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../../../components/Toaster'
import {
  ConfirmAction,
  FactList,
  IndexPage,
  IndexSection,
  type Fact,
  type QueryLike,
} from '../../../../patterns'
import { SectionCard } from '../../../../patterns/SectionCard'
import { mcpToolGrantsApi } from '../../../../features/mcp-tool-grants/api'
import { groupGrantColumns, matchesFilter } from '../../../../features/mcp-tool-grants/columns'
import type {
  GroupGrantRow,
  MCPToolDetail,
  UserGroup,
} from '../../../../features/mcp-tool-grants/types'

const SUBTITLE =
  'Pick which user groups can call this passthrough MCP tool. Grants are checked at MCP tools/list time and at invocation.'

export const Route = createFileRoute('/admin/mcp-tools/$tool_id/grants')({
  component: MCPToolGrantsRoute,
})

function toolFacts(tool: MCPToolDetail): Fact[] {
  const facts: Fact[] = [{ label: 'Name', value: tool.exposed_name || tool.original_name }]
  if (tool.original_name && tool.exposed_name && tool.original_name !== tool.exposed_name) {
    facts.push({ label: 'Upstream', value: tool.original_name })
  }
  if (tool.mode) facts.push({ label: 'Mode', value: tool.mode })
  if (tool.source_id) facts.push({ label: 'Source', value: tool.source_id })
  if (tool.mutating)
    facts.push({ label: 'Mutating', value: 'Yes — each group needs its own opt-in' })
  return facts
}

function MCPToolGrantsRoute() {
  const { tool_id } = Route.useParams()
  const { api } = Route.useRouteContext()
  const client = useMemo(() => mcpToolGrantsApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [filter, setFilter] = useState('')
  const [revoking, setRevoking] = useState<UserGroup | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = useCallback((id: string) => setWriting((c) => [...c, id]), [])
  const endWrite = useCallback((id: string) => setWriting((c) => c.filter((x) => x !== id)), [])

  const toolQuery = useQuery({
    queryKey: ['mcp-tool-grants', 'tool', tool_id],
    queryFn: () => client.tool(tool_id),
  })
  const groupsQuery = useQuery({ queryKey: ['mcp-tool-grants', 'groups'], queryFn: client.groups })

  useEffect(() => {
    if (toolQuery.error) toast('Failed to load tool: ' + toolQuery.error.message, 'error')
  }, [toolQuery.error, toast])
  useEffect(() => {
    if (groupsQuery.error) toast('Failed to load groups: ' + groupsQuery.error.message, 'error')
  }, [groupsQuery.error, toast])

  const rows: GroupGrantRow[] | undefined = useMemo(() => {
    if (!toolQuery.data || !groupsQuery.data) return undefined
    const grants = new Map(toolQuery.data.grant_rows.map((g) => [g.group_id, g.allow_mutating]))
    return groupsQuery.data.map((group) => ({
      group,
      granted: grants.has(group.id),
      allowMutating: grants.get(group.id) === true,
    }))
  }, [toolQuery.data, groupsQuery.data])

  const combined: QueryLike<GroupGrantRow[]> = {
    data: rows,
    isPending: toolQuery.isPending || groupsQuery.isPending,
    isError: toolQuery.isError || groupsQuery.isError,
    error: toolQuery.error ?? groupsQuery.error,
  }

  const invalidateTool = () =>
    queryClient.invalidateQueries({ queryKey: ['mcp-tool-grants', 'tool', tool_id] })

  const grant = useMutation({
    onMutate: (groupId: string) => beginWrite(groupId),
    onSettled: (_r, _e, groupId: string) => endWrite(groupId),
    mutationFn: (groupId: string) => client.grant(tool_id, { group_id: groupId }),
    onSuccess: () => {
      toast('Grant added', 'success')
      return invalidateTool()
    },
    onError: (e: Error) => toast('Update failed: ' + e.message, 'error'),
  })

  const setMutating = useMutation({
    onMutate: (row: GroupGrantRow) => beginWrite(row.group.id),
    onSettled: (_r, _e, row: GroupGrantRow) => endWrite(row.group.id),
    mutationFn: (row: GroupGrantRow) =>
      client.grant(tool_id, { group_id: row.group.id, allow_mutating: !row.allowMutating }),
    onSuccess: (result) => {
      toast(result.allow_mutating ? 'Mutating calls allowed' : 'Mutating calls revoked', 'success')
      return invalidateTool()
    },
    onError: (e: Error) => toast('Update failed: ' + e.message, 'error'),
  })

  const revoke = useMutation({
    onMutate: (groupId: string) => beginWrite(groupId),
    onSettled: (_r, _e, groupId: string) => endWrite(groupId),
    mutationFn: (groupId: string) => client.revoke(tool_id, groupId),
    onSuccess: (_r, groupId) => {
      toast('Grant removed', 'success')
      setRevoking((current) => (current?.id === groupId ? null : current))
      return invalidateTool()
    },
    onError: (e: Error) => toast('Update failed: ' + e.message, 'error'),
  })

  const toggle = useCallback(
    (row: GroupGrantRow) => {
      if (writing.includes(row.group.id)) return
      if (row.granted) setRevoking(row.group)
      else grant.mutate(row.group.id)
    },
    [grant, writing],
  )

  const toggleMutating = useCallback(
    (row: GroupGrantRow) => {
      if (!row.granted || writing.includes(row.group.id)) return
      setMutating.mutate(row)
    },
    [setMutating, writing],
  )

  const closeConfirm = useCallback(() => setRevoking(null), [])
  const revokingBusy = revoking !== null && writing.includes(revoking.id)

  const tool = toolQuery.data
  const back = tool?.source_id
    ? {
        href: `/admin/mcp-sources/${encodeURIComponent(tool.source_id)}`,
        label: '← Back to source',
      }
    : { href: '/admin/mcp-sources', label: '← Back to MCP sources' }

  return (
    <IndexPage
      header={{
        eyebrow: 'Agent Experience',
        title: tool
          ? `Tool grants · ${tool.exposed_name || tool.original_name || tool.tool_id}`
          : 'Tool grants',
        subtitle: SUBTITLE,
        back,
      }}
      intro={
        tool && (
          <SectionCard id="tool" title="Tool">
            <FactList facts={toolFacts(tool)} />
          </SectionCard>
        )
      }
      sections={
        <IndexSection
          title="User groups"
          meta={
            combined.data
              ? `${combined.data.filter((r) => r.granted).length} of ${combined.data.length} granted`
              : undefined
          }
          query={combined}
          search={{
            label: 'Filter groups',
            placeholder: 'Filter groups…',
            value: filter,
            onChange: setFilter,
            matches: matchesFilter,
          }}
          toolbarLabel="Search user groups"
          body={{
            columns: groupGrantColumns(
              toggle,
              writing,
              tool?.mutating ? { onToggle: toggleMutating } : undefined,
            ),
            rowKey: (row) => row.group.id,
            onRowActivate: toggle,
            messages: {
              loading: 'Loading groups…',
              empty: (
                <>
                  No user groups defined. Create one on <a href="/admin/access">/admin/access</a>{' '}
                  first.
                </>
              ),
              nothingFound: `No groups matching "${filter}".`,
              failed:
                combined.error instanceof Error
                  ? 'Failed to load: ' + combined.error.message
                  : undefined,
            },
          }}
        />
      }
    >
      <ConfirmAction
        open={revoking !== null}
        title="Revoke tool grant?"
        body={revoking ? `"${revoking.name}" will lose access to this tool.` : undefined}
        confirmLabel="Revoke"
        busyLabel="Revoking…"
        busy={revokingBusy}
        onCancel={closeConfirm}
        onConfirm={() => revoking && revoke.mutate(revoking.id)}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
