import { useEffect, useMemo, useState } from 'react'
import type { components } from '../../api/schema'
import { useCopy } from '../../patterns/useCopy'
import {
  authHeaderFrom,
  DEFAULT_INSTRUCTION,
  suggestName,
  surfaceState,
  watchChannelApi,
  type ChannelKind,
  type Surface,
  type WatchChannel,
  type WatchChannelCreate,
  type WatchChannelsResponse,
  type WatcherAgent,
} from './watchChannelApi'

type WatchChannelUpdate = components['schemas']['WatchChannelUpdate']

export interface ChannelDraftOptions {
  api: ReturnType<typeof watchChannelApi>
  channels: WatchChannel[]
  surfaces: WatchChannelsResponse['surface_status'] | undefined
  agents: WatcherAgent[] | undefined
  agentsFailed: boolean
  refreshAgents: () => Promise<WatcherAgent[]>
  editing?: WatchChannel
}

export type HeaderMode = 'keep' | 'replace' | 'remove'

export const HEADER_BOUND_TO_URL =
  'The auth header only goes to the URL it was set for. Enter it again or remove it.'
const NAME_REQUIRED = 'Give it a name, so you can pick it again.'
const URL_REQUIRED = "Enter the receiver's URL."
const INSTRUCTION_REQUIRED = 'Tell your agent what to do with each change.'

export type ChannelDraftBusy = 'create' | 'refresh' | null

export function useChannelDraft({
  api,
  channels,
  surfaces,
  agents,
  agentsFailed,
  refreshAgents,
  editing,
}: ChannelDraftOptions) {
  const [kind, setKind] = useState<ChannelKind>(editing?.target_kind === 'url' ? 'url' : 'agent')
  const [agentId, setAgentId] = useState('')
  const [instruction, setInstruction] = useState(editing?.instruction ?? DEFAULT_INSTRUCTION)
  const [deliverTo, setDeliverTo] = useState<Surface>(
    (editing?.deliver_to as Surface | null | undefined) ?? 'agnes',
  )
  const [url, setUrl] = useState(editing?.url ?? '')
  const [headerName, setHeaderName] = useState('')
  const [headerValue, setHeaderValue] = useState('')
  const [headerMode, setHeaderMode] = useState<HeaderMode>('keep')
  const [digest, setDigest] = useState(String(editing?.digest_minutes ?? 15))
  const [name, setName] = useState<string | null>(editing?.name ?? null)
  const [created, setCreated] = useState<WatcherAgent | null>(null)
  const [createError, setCreateError] = useState<string | null>(null)
  const [busy, setBusy] = useState<ChannelDraftBusy>(null)
  const { copy, copied } = useCopy(1500)

  const agentRows = useMemo(() => agents ?? [], [agents])
  const hasAgents = !agentsFailed && agentRows.length > 0
  const shownName = name ?? suggestName(kind, channels)

  useEffect(() => {
    if (agentsFailed && !editing) setKind('url')
  }, [agentsFailed, editing])

  useEffect(() => {
    const first = agentRows[0]
    if (first && !agentRows.some((a) => a.id === agentId)) setAgentId(first.id)
  }, [agentRows, agentId])

  useEffect(() => {
    if (editing) return
    if (deliverTo !== 'agnes' && surfaceState(surfaces, deliverTo) !== 'ready')
      setDeliverTo('agnes')
  }, [surfaces, deliverTo, editing])

  const refresh = async () => {
    setBusy('refresh')
    try {
      await refreshAgents()
    } finally {
      setBusy(null)
    }
  }

  const createAgent = async () => {
    setBusy('create')
    setCreateError(null)
    try {
      const agent = await api.createAgent(DEFAULT_INSTRUCTION)
      await refreshAgents()
      setAgentId(agent.id)
      setCreated(agent)
    } catch (e) {
      setCreated(null)
      setCreateError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const copyInstruction = () => copy(DEFAULT_INSTRUCTION)

  const payload = (): WatchChannelCreate => {
    const body: WatchChannelCreate = {
      name: shownName.trim(),
      target_kind: kind,
      digest_minutes: parseInt(digest, 10) || 0,
      deliver_to: 'agnes',
      is_default: false,
    }
    if (!body.name) throw new Error(NAME_REQUIRED)
    if (kind === 'url') {
      body.url = url.trim()
      if (!body.url) throw new Error(URL_REQUIRED)
      const authHeader = authHeaderFrom(headerName, headerValue)
      if (authHeader) body.auth_header = authHeader
      return body
    }
    body.agent = agentId
    body.instruction = instruction.trim()
    body.deliver_to = deliverTo
    if (!body.agent || !hasAgents)
      throw new Error('Create a watcher agent first, then refresh the list.')
    if (!body.instruction) throw new Error(INSTRUCTION_REQUIRED)
    return body
  }

  const urlChanged = !!editing && url.trim() !== (editing.url ?? '')

  const changes = (): WatchChannelUpdate => {
    if (!editing) throw new Error('Nothing to update.')
    const patch: WatchChannelUpdate = {}
    const nextName = shownName.trim()
    if (!nextName) throw new Error(NAME_REQUIRED)
    if (nextName !== editing.name) patch.name = nextName
    const nextDigest = parseInt(digest, 10) || 0
    if (nextDigest !== (editing.digest_minutes ?? 0)) patch.digest_minutes = nextDigest
    if (kind === 'url') {
      if (!url.trim()) throw new Error(URL_REQUIRED)
      if (urlChanged) patch.url = url.trim()
      if (!editing.auth_header_set) {
        const authHeader = authHeaderFrom(headerName, headerValue)
        if (authHeader) patch.auth_header = authHeader
      } else if (headerMode === 'remove') patch.auth_header = null
      else if (headerMode === 'replace') {
        const authHeader = authHeaderFrom(headerName, headerValue)
        if (!authHeader)
          throw new Error('Enter the new auth header name and value, or keep the current one.')
        patch.auth_header = authHeader
      } else if (urlChanged) throw new Error(HEADER_BOUND_TO_URL)
      return patch
    }
    if (!instruction.trim()) throw new Error(INSTRUCTION_REQUIRED)
    if (instruction.trim() !== editing.instruction) patch.instruction = instruction.trim()
    if (deliverTo !== editing.deliver_to) patch.deliver_to = deliverTo
    return patch
  }

  const create = async (): Promise<WatchChannel> => {
    const made = await api.createChannel(payload())
    setHeaderName('')
    setHeaderValue('')
    setUrl('')
    setName(null)
    return made
  }

  return {
    kind,
    setKind,
    agentId,
    setAgentId,
    instruction,
    setInstruction,
    deliverTo,
    setDeliverTo,
    url,
    setUrl,
    urlChanged,
    headerName,
    setHeaderName,
    headerValue,
    setHeaderValue,
    headerMode,
    setHeaderMode,
    editing,
    changes,
    digest,
    setDigest,
    shownName,
    setName,
    created,
    createError,
    busy,
    copied,
    agentRows,
    hasAgents,
    agents,
    agentsFailed,
    surfaces,
    refresh,
    createAgent,
    copyInstruction,
    create,
  }
}

export type ChannelDraft = ReturnType<typeof useChannelDraft>
