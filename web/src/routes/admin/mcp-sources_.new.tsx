import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState } from 'react'
import { BuilderShell, Note, useBuilderConversation, type BuilderTurnRequest } from '../../patterns'
import { connectionError, mcpSourceBuilderApi } from '../../features/mcp-source-builder/api'
import {
  EMPTY_DRAFT,
  applyPatch,
  connectionKey,
  connectionPayload,
  hostIdentifier,
  isDirty,
  isValidName,
  saveBlocker,
  type BuilderTool,
  type McpDraft,
  type McpPatch,
} from '../../features/mcp-source-builder/draft'
import { registerLabel, saveFailure, saveSource } from '../../features/mcp-source-builder/save'
import { SourceForm } from '../../features/mcp-source-builder/SourceForm'
import { SaveButton } from '../../features/semantic-model-builder/SaveButton'

export const Route = createFileRoute('/admin/mcp-sources_/new')({
  component: McpSourceBuilderRoute,
})

const INTRO = `Hi! I will help you connect an MCP server. Tell me where it runs and how it signs in — for example, "a Jira server over HTTPS with a bearer token" — and I will fill in the connection on the right.

An **MCP source** is an outside server whose tools Agnes offers to agents. You choose which of its tools to turn on and which groups may use them.`

function McpSourceBuilderRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => mcpSourceBuilderApi(api), [api])
  const groups = useQuery({ queryKey: ['admin-groups'], queryFn: client.groups })

  const [draft, setDraft] = useState<McpDraft>(EMPTY_DRAFT)
  const [secret, setSecret] = useState('')
  const [tools, setTools] = useState<BuilderTool[]>([])
  const [groupIds, setGroupIds] = useState<string[]>([])
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [savedId, setSavedId] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const sent = useRef<McpDraft>(EMPTY_DRAFT)
  const latestCheck = useRef(0)
  const lastCheckedKey = useRef<string | null>(null)

  const send = useCallback(
    (request: BuilderTurnRequest<McpDraft>, signal: AbortSignal) => {
      sent.current = request.draft
      return client.turn(request, signal)
    },
    [client],
  )
  const onPatch = useCallback(
    (patch: McpPatch) => setDraft((current) => applyPatch(current, patch, sent.current)),
    [],
  )
  const conversation = useBuilderConversation<McpDraft, McpPatch>({
    draft,
    send,
    onPatch,
  })

  const check = () => {
    const checked = draft
    const key = connectionKey(checked)
    const request = ++latestCheck.current
    setChecking(true)
    setCheckError(null)
    client
      .previewIntrospect({
        ...connectionPayload(checked),
        ...(secret.trim() && checked.auth_method === 'bearer'
          ? { secret_value: secret.trim() }
          : {}),
      })
      .then((found) => {
        if (request !== latestCheck.current) return
        const previous = new Map(
          lastCheckedKey.current === key ? tools.map((tool) => [tool.name, tool.enabled]) : [],
        )
        lastCheckedKey.current = key
        setTools(
          found.map((tool) => ({ ...tool, enabled: previous.get(tool.name) ?? tool.enabled })),
        )
        setDraft((current) =>
          connectionKey(current) === key
            ? {
                ...current,
                name: isValidName(current.name)
                  ? current.name
                  : hostIdentifier(current.url) || current.name,
                introspected: true,
                tool_names: found.map((tool) => tool.name),
              }
            : current,
        )
      })
      .catch((error: unknown) => {
        if (request === latestCheck.current) setCheckError(connectionError(error))
      })
      .finally(() => {
        if (request === latestCheck.current) setChecking(false)
      })
  }

  const save = () => {
    setSaving(true)
    setMessage(null)
    saveSource(client, { draft, secret, tools, groupIds, groups: groups.data ?? [], savedId })
      .then((url) => {
        window.location.href = url
      })
      .catch((error: unknown) => {
        const failure = saveFailure(error)
        if (failure.savedId) setSavedId(failure.savedId)
        setMessage(failure.text)
        setSaving(false)
      })
  }

  const blocker = saveBlocker(draft)

  return (
    <BuilderShell
      header={{
        title: 'New MCP source',
        back: { href: '/admin/mcp-sources', label: 'MCP sources' },
        primaryAction: (
          <SaveButton
            verb={registerLabel(draft, tools, groupIds, groups.data ?? [])}
            saving={saving}
            disabled={!!blocker || checking}
            onSave={save}
          />
        ),
      }}
      conversation={conversation}
      intro={INTRO}
      placeholder="Tell me about the server you want to connect…"
      config={
        <div className="tw:flex tw:flex-col tw:gap-3">
          {message && (
            <Note tone="warn" heading="Not everything was saved">
              {message}
            </Note>
          )}
          {blocker && !message && <Note tone="neutral">{blocker}</Note>}
          <SourceForm
            draft={draft}
            onChange={setDraft}
            secret={secret}
            onSecretChange={setSecret}
            tools={tools}
            onToolsChange={setTools}
            checking={checking}
            checkError={checkError}
            onCheck={check}
            groups={groups.data}
            groupsFailed={groups.isError}
            groupIds={groupIds}
            onGroupIdsChange={setGroupIds}
            disabled={saving}
          />
        </div>
      }
      configLabel="Configuration"
      configHint="the connection, its tools and who may use them, editable by hand"
      dirty={!saving && isDirty(draft)}
    />
  )
}
