import { useQuery } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'
import {
  useBuilderConversation,
  type BuilderMessage,
  type BuilderTurnRequest,
} from '../../patterns'
import { connectionError, type McpSourceBuilderApi } from './api'
import {
  EMPTY_DRAFT,
  applyPatch,
  connectionKey,
  connectionPayload,
  hostIdentifier,
  isValidName,
  type BuilderTool,
  type McpDraft,
  type McpPatch,
} from './draft'

export interface BuilderStart {
  draft: McpDraft
  tools: BuilderTool[]
  groupIds: string[]
}

export interface BuilderStoredTools {
  stored?: ReadonlyMap<string, boolean>
}

const BLANK: BuilderStart = { draft: EMPTY_DRAFT, tools: [], groupIds: [] }

export function useMcpBuilder(
  client: McpSourceBuilderApi,
  start: BuilderStart = BLANK,
  initialMessages: BuilderMessage[] = [],
) {
  const groups = useQuery({ queryKey: ['admin-groups'], queryFn: client.groups })
  const [draft, setDraft] = useState<McpDraft>(start.draft)
  const [secret, setSecret] = useState('')
  const [tools, setTools] = useState<BuilderTool[]>(start.tools)
  const [groupIds, setGroupIds] = useState<string[]>(start.groupIds)
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState<string | null>(null)
  const sent = useRef<McpDraft>(start.draft)
  const latestCheck = useRef(0)
  const stored = useRef<ReadonlyMap<string, boolean>>(new Map())
  const lastCheckedKey = useRef<string | null>(
    start.tools.length ? connectionKey(start.draft) : null,
  )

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
    initialMessages,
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
          found.map((tool) => ({
            ...tool,
            enabled: previous.get(tool.name) ?? stored.current.get(tool.name) ?? tool.enabled,
          })),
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

  const seed = useCallback((next: BuilderStart & BuilderStoredTools) => {
    stored.current = next.stored ?? new Map()
    setDraft(next.draft)
    setTools(next.tools)
    setGroupIds(next.groupIds)
    setSecret('')
    sent.current = next.draft
    lastCheckedKey.current = next.tools.length ? connectionKey(next.draft) : null
  }, [])

  return {
    seed,
    groups,
    conversation,
    draft,
    setDraft,
    secret,
    setSecret,
    tools,
    setTools,
    groupIds,
    setGroupIds,
    checking,
    checkError,
    check,
  }
}
