import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import {
  ConfirmAction,
  DetailPage,
  LoadFailed,
  type EditableRowEntry,
  type OverflowMenuItem,
} from '../../patterns'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { StateView } from '../../patterns/StateView'
import { errorMessage, mcpSourcesApi, oauthDiscoveryDetail } from '../../features/mcp-sources/api'
import { mcpSourceDetailApi } from '../../features/mcp-source-detail/api'
import {
  myConnectionState,
  myTestMessage,
  subtitleText,
  testMessage,
} from '../../features/mcp-source-detail/copy'
import { settingsRequest } from '../../features/mcp-source-detail/settings'
import {
  StatusNotes,
  EditInBuilderButton,
  TestConnectionButton,
  asideSections,
  headerFacts,
  headerStatus,
  mainSections,
} from '../../features/mcp-source-detail/sections'
import {
  materializeMessage,
  readOnlyMarkError,
  readOnlyMarkSaved,
  saveSummary,
  toSelection,
  toolRequest,
  type SaveOutcome,
} from '../../features/mcp-source-detail/tools'
import type { MCPToolProposal, MCPToolSummary } from '../../features/mcp-source-detail/types'
import { mcpHeaderMedia } from '../../features/mcp-sources/McpIcon'
import { sourceLabel } from '../../features/mcp-sources/displayName'
import { useValidatedSearch } from '../../useValidatedSearch'

type SourceSearch = { connected?: string; connect_error?: string }

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

export const Route = createFileRoute('/admin/mcp-sources_/$source_id')({
  validateSearch: (raw: Record<string, unknown>): SourceSearch => ({
    connected: text(raw.connected),
    connect_error: text(raw.connect_error),
  }),
  remountDeps: ({ params }) => params.source_id,
  component: McpSourceDetailRoute,
})

type Confirm =
  | { kind: 'clear-secret' }
  | { kind: 'disconnect' }
  | { kind: 'delete-source' }
  | { kind: 'delete'; tool: MCPToolSummary }
  | { kind: 'reintrospect' }

const EMPTY_MANUAL: FormValues = {
  client_id: '',
  client_secret: '',
  authorization_endpoint: '',
  token_endpoint: '',
  issuer: '',
  scopes: '',
}

function str(values: FormValues, name: string): string {
  const value = values[name]
  return typeof value === 'string' ? value.trim() : ''
}

function McpSourceDetailRoute() {
  const { source_id } = Route.useParams()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => mcpSourceDetailApi(api), [api])
  const sources = useMemo(() => mcpSourcesApi(api), [api])
  const queryClient = useQueryClient()
  const form = useFormSections()

  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [proposals, setProposals] = useState<MCPToolProposal[] | null>(null)
  const [toolsDirty, setToolsDirty] = useState(false)
  const [manual, setManual] = useState<{
    open: boolean
    generation: number
    values: FormValues
    agentRedirectUri: string | null
  }>({ open: false, generation: 0, values: EMPTY_MANUAL, agentRedirectUri: null })
  const [busyToolId, setBusyToolId] = useState<string | null>(null)

  const queryKey = ['mcp-source', source_id] as const
  const myKey = ['mcp-source', source_id, 'my-secret'] as const
  const connect = { connected: search.connected, connect_error: search.connect_error }
  const query = useQuery({
    queryKey: [...queryKey, connect],
    queryFn: () => client.get(source_id, connect),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === source_id ? previous : undefined,
  })
  const perUser = query.data?.scope === 'per_user'
  const access = useQuery({
    queryKey: [...queryKey, 'member-access'],
    queryFn: () => client.memberAccess(source_id),
    retry: false,
  })
  const writes = useMutation({
    mutationFn: async (on: boolean) => {
      const current = await client.memberAccess(source_id)
      return client.setMemberAccess(source_id, current.group_ids, on)
    },
    onSuccess: (_, on) => {
      toast(on ? 'Write tools are now allowed' : 'Write tools are now off', 'success')
      void queryClient.invalidateQueries({ queryKey: [...queryKey, 'member-access'] })
    },
    onError: (e) =>
      toast(`Could not change write tools: ${errorMessage(e, 'unknown error')}`, 'error'),
  })
  const groupList = useQuery({
    queryKey: ['mcp-source-groups'],
    queryFn: () => sources.groups(),
    enabled: access.data?.enabled === true,
  })
  const my = useQuery({
    queryKey: myKey,
    queryFn: () => client.mySecret(source_id),
    enabled: perUser,
  })

  useEffect(() => {
    if (query.data)
      document.title = `${sourceLabel(query.data)} — MCP source — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  const connectResult = query.data?.connect_result
  useEffect(() => {
    if (!connectResult) return
    if (connectResult.error) toast(`Connect failed: ${connectResult.error}`, 'error')
    if (connectResult.connected) toast('Connected', 'success')
    void navigate({ resetScroll: false, search: {}, replace: true })
  }, [connectResult, navigate])

  const refresh = () => queryClient.invalidateQueries({ queryKey })
  const refreshMine = () => queryClient.invalidateQueries({ queryKey: myKey })

  const test = useMutation({
    mutationFn: () => client.test(source_id),
    onSuccess: (result) => {
      const { ok, message } = testMessage(result)
      toast(message, ok ? 'success' : 'error')
      return refresh()
    },
    onError: (e) => toast(`Failed: ${errorMessage(e, 'unknown error')}`, 'error'),
  })

  const clearSecret = useMutation({
    mutationFn: () => client.clearSecret(source_id),
    onSuccess: () => {
      toast('Vault secret cleared', 'success')
      setConfirm(null)
      return refresh()
    },
    onError: (e) => toast(`Clear failed: ${errorMessage(e, 'unknown error')}`, 'error'),
  })

  const register = useMutation({
    mutationFn: () => sources.registerOAuthClient(source_id),
    onSuccess: () => {
      toast('OAuth client registered', 'success')
      setManual((m) => ({ ...m, open: false }))
      return refresh()
    },
    onError: (e) => {
      const detail = oauthDiscoveryDetail(e)
      toast(errorMessage(e, 'Registration failed'), 'error')
      if (detail) {
        setManual((m) => ({
          open: true,
          generation: m.generation + 1,
          values: {
            ...EMPTY_MANUAL,
            authorization_endpoint: detail.authorizationEndpoint,
            token_endpoint: detail.tokenEndpoint,
            issuer: detail.issuer,
            scopes: detail.scopes,
          },
          agentRedirectUri: detail.agentClient ? detail.redirectUri : null,
        }))
      }
    },
  })

  const disconnect = useMutation({
    mutationFn: () =>
      query.data?.auth_method === 'oauth'
        ? client.disconnectOAuth(source_id)
        : client.clearMySecret(source_id),
    onSuccess: () => {
      toast('Disconnected', 'success')
      setConfirm(null)
      return refreshMine()
    },
    onError: (e) => toast(errorMessage(e, 'Disconnect failed'), 'error'),
  })

  const removeSource = useMutation({
    mutationFn: () => sources.remove(source_id),
    onSuccess: () => {
      toast('MCP source deleted', 'success')
      setConfirm(null)
      void queryClient.invalidateQueries({ queryKey: ['mcp-sources'] })
      return navigate({ to: '/admin/mcp-sources' })
    },
    onError: (e) => toast(`Delete failed: ${errorMessage(e, 'unknown error')}`, 'error'),
  })

  const introspect = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => client.classify(source_id),
    onSuccess: setProposals,
    onError: (e) => toast(`Introspect failed: ${errorMessage(e, 'unknown error')}`, 'error'),
  })

  const removeTool = useMutation({
    mutationFn: (tool: MCPToolSummary) => client.deleteTool(tool.tool_id),
    onSuccess: () => {
      toast('Tool deleted', 'success')
      setConfirm(null)
      return refresh()
    },
    onError: (e) => toast(`Delete failed: ${errorMessage(e, 'unknown error')}`, 'error'),
  })

  const readOnlyMark = useMutation({
    mutationFn: ({ tool, marked }: { tool: MCPToolSummary; marked: boolean; undo?: boolean }) =>
      client.updateTool(tool.tool_id, { admin_read_only: marked }),
    onSuccess: (_, { tool, marked, undo }) => {
      toast(
        readOnlyMarkSaved(tool, marked),
        'success',
        undo
          ? {}
          : {
              action: {
                label: 'Undo',
                onClick: () => readOnlyMark.mutate({ tool, marked: !marked, undo: true }),
              },
            },
      )
      return refresh()
    },
    onError: (e) => {
      toast(readOnlyMarkError(e), 'error')
      return refresh()
    },
  })

  const approveInstructions = useMutation({
    mutationFn: (sha: string) => client.approveInstructions(source_id, sha),
    onSuccess: () => {
      toast('Instructions approved; the model receives them from the next connection', 'success')
      return refresh()
    },
    onError: (e) => {
      toast(`Approve failed: ${errorMessage(e, 'unknown error')}`, 'error')
      return refresh()
    },
  })

  const revokeInstructions = useMutation({
    mutationFn: () => client.revokeInstructions(source_id),
    onSuccess: () => {
      toast('The model no longer receives these instructions', 'success')
      return refresh()
    },
    onError: (e) => toast(`Failed: ${errorMessage(e, 'unknown error')}`, 'error'),
  })

  const materialize = async (tool: MCPToolSummary) => {
    setBusyToolId(tool.tool_id)
    try {
      const { ok, message } = materializeMessage(await client.materialize(source_id, tool.tool_id))
      toast(message, ok ? 'success' : 'error')
    } catch (e) {
      toast(`Materialize failed: ${errorMessage(e, 'unknown error')}`, 'error')
    } finally {
      setBusyToolId(null)
    }
  }

  const saveTools = async (entries: EditableRowEntry<MCPToolProposal>[]) => {
    const registered = query.data?.tools ?? []
    const outcome: SaveOutcome = { saved: 0, createdMutating: 0, tightened: 0, failures: [] }
    const selections = entries.flatMap(({ row, values }) => {
      const selection = toSelection(row, values)
      return selection ? [{ row, selection }] : []
    })
    if (!selections.length) throw new Error('Choose a mode other than skip for at least one tool.')
    for (const { row, selection } of selections) {
      const request = toolRequest(source_id, selection, registered)
      try {
        if (request.kind === 'update') {
          await client.updateTool(request.toolId, request.body)
          if (request.tightens) outcome.tightened += 1
        } else {
          await client.createTool(request.body)
          if (request.body.mode === 'passthrough' && request.body.mutating) {
            outcome.createdMutating += 1
          }
        }
        outcome.saved += 1
      } catch (e) {
        outcome.failures.push({ row: row.name, detail: errorMessage(e, 'unknown error') })
      }
    }
    const { ok, message } = saveSummary(outcome)
    await refresh()
    if (!ok) throw new Error(message)
    setProposals((current) => current && [...current])
    toast(message, 'success')
  }

  const confirmBusy =
    clearSecret.isPending || disconnect.isPending || removeTool.isPending || removeSource.isPending

  const menuFor = (d: NonNullable<typeof query.data>): OverflowMenuItem[] => {
    const connected = my.data ? myConnectionState(my.data) !== 'none' : false
    return [
      ...(d.has_vault_secret
        ? [
            {
              label: 'Clear vault secret',
              danger: true,
              onSelect: () => setConfirm({ kind: 'clear-secret' }),
            },
          ]
        : []),
      ...(perUser && connected
        ? [
            {
              label: 'Disconnect your connection',
              danger: true,
              onSelect: () => setConfirm({ kind: 'disconnect' }),
            },
          ]
        : []),
      {
        label: 'Delete source',
        danger: true,
        onSelect: () => setConfirm({ kind: 'delete-source' }),
      },
    ]
  }

  return (
    <DetailPage
      query={query}
      header={(d) => ({
        eyebrow: 'MCP source',
        title: sourceLabel(d),
        subtitle: subtitleText(d),
        back: { href: '/admin/mcp-sources', label: 'All MCP sources' },
        media: mcpHeaderMedia(d.catalog_slug, d.catalog_icon_name || sourceLabel(d)),
        status: headerStatus(d),
        facts: headerFacts(d),
        primaryAction: (
          <TestConnectionButton pending={test.isPending} onTest={() => test.mutate()} />
        ),
        secondaryAction: <EditInBuilderButton sourceId={d.id} />,
        menu: menuFor(d),
      })}
      notes={(d) => <StatusNotes source={d} />}
      sections={(d) =>
        mainSections(d, {
          memberAccess:
            access.isError || groupList.isError
              ? {
                  enabled: false,
                  allowWrites: false,
                  groups: [],
                  retry: () => {
                    void access.refetch()
                    void groupList.refetch()
                  },
                }
              : access.data && !(access.data.enabled && groupList.isPending)
                ? {
                    enabled: access.data.enabled,
                    allowWrites: access.data.allow_writes,
                    onAllowWritesChange: (on: boolean) => writes.mutate(on),
                    savingWrites: writes.isPending,
                    groups: access.data.group_ids.map((id) => {
                      const group = groupList.data?.find((candidate) => candidate.id === id)
                      return { id, name: group ? group.display_name || group.name : id }
                    }),
                  }
                : null,
          form: (section) => form.body(section, source_id),
          onSetSecret: async (values) => {
            const value = str(values, 'value')
            if (!value) throw new Error('Enter a secret value first')
            await client.setSecret(source_id, value)
            toast('Vault secret saved', 'success')
            await refresh()
          },
          onSaveSettings: async (values) => {
            await client.update(source_id, settingsRequest(values, d.display_name ?? null))
            toast('Config saved', 'success')
            await refresh()
          },
          oauth: {
            registering: register.isPending,
            onRegister: () => register.mutate(),
            manual,
            onOpenManual: () =>
              setManual((m) => ({
                open: true,
                generation: m.generation + 1,
                values: {
                  ...EMPTY_MANUAL,
                  authorization_endpoint: d.oauth_client?.authorization_endpoint ?? '',
                  token_endpoint: d.oauth_client?.token_endpoint ?? '',
                  issuer: d.oauth_client?.issuer ?? '',
                  scopes: d.oauth_client?.scopes ?? '',
                },
                agentRedirectUri: d.oauth_client?.google_sign_in_client
                  ? (d.oauth_client.redirect_uri ?? null)
                  : null,
              })),
            onSaveManual: async (values) => {
              const issuer = str(values, 'issuer')
              const scopes = str(values, 'scopes')
              const secret = str(values, 'client_secret')
              await sources.setOAuthClient(source_id, {
                client_id: str(values, 'client_id'),
                ...(secret ? { client_secret: secret } : {}),
                authorization_endpoint: str(values, 'authorization_endpoint'),
                token_endpoint: str(values, 'token_endpoint'),
                ...(issuer ? { issuer } : {}),
                ...(scopes ? { scopes } : {}),
              })
              toast('OAuth client saved', 'success')
              setManual((m) => ({ ...m, open: false }))
              await refresh()
            },
          },
          my: {
            status: my.data,
            failed: my.isError,
            onSave: async (values) => {
              const value = str(values, 'value')
              if (!value) throw new Error('Paste your token first')
              await client.setMySecret(source_id, value)
              toast('Connected', 'success')
              await refreshMine()
            },
            onTest: async () => myTestMessage(await client.testMySecret(source_id)),
          },
          discover: {
            proposals,
            introspecting: introspect.isPending,
            onIntrospect: () =>
              toolsDirty ? setConfirm({ kind: 'reintrospect' }) : introspect.mutate(),
            onSave: saveTools,
            onDirtyChange: (dirty) => {
              setToolsDirty(dirty)
              form.onDirtyChange('discover-tools', dirty)
            },
          },
          instructions: {
            busy: approveInstructions.isPending || revokeInstructions.isPending,
            onApprove: (sha) => approveInstructions.mutate(sha),
            onRevoke: () => revokeInstructions.mutate(),
          },
          tools: {
            onMaterialize: (tool) => void materialize(tool),
            onDelete: (tool) => setConfirm({ kind: 'delete', tool }),
            busyToolId,
            onReadOnlyMark: (tool, marked) => readOnlyMark.mutate({ tool, marked }),
            markingToolId: readOnlyMark.isPending
              ? (readOnlyMark.variables?.tool.tool_id ?? null)
              : null,
          },
        })
      }
      aside={asideSections}
      loading="Loading MCP source…"
      failed={<LoadFailed what="this MCP source" query={query} />}
      notFound={<StateView state="not_found" message="This MCP source no longer exists." />}
    >
      {form.guard}
      <ConfirmAction
        open={confirm !== null}
        title={
          confirm?.kind === 'clear-secret'
            ? 'Clear vault secret?'
            : confirm?.kind === 'disconnect'
              ? 'Disconnect?'
              : confirm?.kind === 'reintrospect'
                ? 'Discard tool selections?'
                : confirm?.kind === 'delete-source'
                  ? 'Delete MCP source?'
                  : 'Delete tool?'
        }
        body={
          confirm?.kind === 'clear-secret'
            ? 'The stored secret will be removed. This source will fall back to its host env var (if any).'
            : confirm?.kind === 'disconnect'
              ? query.data?.auth_method === 'oauth'
                ? 'Disconnect your OAuth connection for this source?'
                : 'Remove your personal token for this source?'
              : confirm?.kind === 'reintrospect'
                ? 'Introspecting again replaces the discovered tools and discards the selections you have not saved.'
                : confirm?.kind === 'delete'
                  ? `Delete "${confirm.tool.exposed_name}"? The tool will be removed from the registry.`
                  : confirm?.kind === 'delete-source'
                    ? `Remove "${query.data?.name || source_id}" and all its registered tools? Analysts lose access to it right away. This cannot be undone.`
                    : ''
        }
        confirmLabel={
          confirm?.kind === 'clear-secret'
            ? 'Clear'
            : confirm?.kind === 'disconnect'
              ? 'Disconnect'
              : confirm?.kind === 'reintrospect'
                ? 'Introspect'
                : 'Delete'
        }
        busyLabel="Working…"
        busy={confirmBusy}
        tone="danger"
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm?.kind === 'clear-secret') clearSecret.mutate()
          else if (confirm?.kind === 'disconnect') disconnect.mutate()
          else if (confirm?.kind === 'delete') removeTool.mutate(confirm.tool)
          else if (confirm?.kind === 'delete-source') removeSource.mutate()
          else if (confirm?.kind === 'reintrospect') {
            setConfirm(null)
            introspect.mutate()
          }
        }}
      />
    </DetailPage>
  )
}
