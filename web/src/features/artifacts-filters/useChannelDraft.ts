import { copyToClipboard } from '@keboola/design'
import { useEffect, useMemo, useState } from 'react'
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

export interface ChannelDraftOptions {
  api: ReturnType<typeof watchChannelApi>
  channels: WatchChannel[]
  surfaces: WatchChannelsResponse['surface_status'] | undefined
  agents: WatcherAgent[] | undefined
  agentsFailed: boolean
  refreshAgents: () => Promise<WatcherAgent[]>
}

export type ChannelDraftBusy = 'create' | 'refresh' | null

export function useChannelDraft({
  api,
  channels,
  surfaces,
  agents,
  agentsFailed,
  refreshAgents,
}: ChannelDraftOptions) {
  const [kind, setKind] = useState<ChannelKind>('agent')
  const [agentId, setAgentId] = useState('')
  const [instruction, setInstruction] = useState(DEFAULT_INSTRUCTION)
  const [deliverTo, setDeliverTo] = useState<Surface>('agnes')
  const [url, setUrl] = useState('')
  const [headerName, setHeaderName] = useState('')
  const [headerValue, setHeaderValue] = useState('')
  const [digest, setDigest] = useState('15')
  const [name, setName] = useState<string | null>(null)
  const [created, setCreated] = useState<WatcherAgent | null>(null)
  const [createError, setCreateError] = useState<string | null>(null)
  const [busy, setBusy] = useState<ChannelDraftBusy>(null)
  const [copied, setCopied] = useState(false)

  const agentRows = useMemo(() => agents ?? [], [agents])
  const hasAgents = !agentsFailed && agentRows.length > 0
  const shownName = name ?? suggestName(kind, channels)

  useEffect(() => {
    if (agentsFailed) setKind('url')
  }, [agentsFailed])

  useEffect(() => {
    const first = agentRows[0]
    if (first && !agentRows.some((a) => a.id === agentId)) setAgentId(first.id)
  }, [agentRows, agentId])

  useEffect(() => {
    if (deliverTo !== 'agnes' && surfaceState(surfaces, deliverTo) !== 'ready')
      setDeliverTo('agnes')
  }, [surfaces, deliverTo])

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

  const copyInstruction = async () => {
    await copyToClipboard(DEFAULT_INSTRUCTION)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const payload = (): WatchChannelCreate => {
    const body: WatchChannelCreate = {
      name: shownName.trim(),
      target_kind: kind,
      digest_minutes: parseInt(digest, 10) || 0,
      deliver_to: 'agnes',
      is_default: false,
    }
    if (!body.name) throw new Error('Give it a name, so you can pick it again.')
    if (kind === 'url') {
      body.url = url.trim()
      if (!body.url) throw new Error("Enter the receiver's URL.")
      const authHeader = authHeaderFrom(headerName, headerValue)
      if (authHeader) body.auth_header = authHeader
      return body
    }
    body.agent = agentId
    body.instruction = instruction.trim()
    body.deliver_to = deliverTo
    if (!body.agent || !hasAgents)
      throw new Error('Create a watcher agent first, then refresh the list.')
    if (!body.instruction) throw new Error('Tell your agent what to do with each change.')
    return body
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
    headerName,
    setHeaderName,
    headerValue,
    setHeaderValue,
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
