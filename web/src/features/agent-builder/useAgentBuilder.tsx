import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { flashToast, toast } from '../../patterns/toast'
import { fetchAgentDetail } from '../agents-list/agentQueries'
import { agentBuilderApi } from '../agent-settings/api'
import { toolsetKey } from '../agent-settings/useIngredients'
import {
  NEW_AGENT_ID,
  displayName,
  isShared,
  newAgent,
  parseAgent,
  readyBlocker,
  saveErrorText,
  savedToastText,
  snapshot,
  type BuilderAgent,
  type IndexRow,
  type PageContext,
  type WorkingCopy,
} from '../agent-settings/model'

export interface BuilderSearch {
  open?: string
  new?: boolean
  template?: string
  section?: string
  focus?: string
  schedule?: string
  newSchedule?: boolean
  tool?: string
  tab?: 'preview'
  share?: boolean
  fromTemplate?: boolean
}

export interface BuilderOptions {
  onCreated?: (created: BuilderAgent) => Promise<unknown>
}

export type BuilderLoad =
  | { kind: 'loading' }
  | { kind: 'failed'; error: unknown; refetch: () => unknown }
  | { kind: 'ready'; agent: BuilderAgent; row: IndexRow | null; context: PageContext }

const LIST_SEARCH_KEY = 'agnes.agents.listSearch'

function rememberedListSearch(): URLSearchParams {
  try {
    return new URLSearchParams(sessionStorage.getItem(LIST_SEARCH_KEY) ?? '')
  } catch {
    return new URLSearchParams()
  }
}

export function exitAddress(
  agentId: string | null,
  arrival: Pick<BuilderSearch, 'open' | 'share' | 'fromTemplate'> = {},
): string {
  const keep = new URLSearchParams()
  if (arrival.share && arrival.open) {
    keep.set('open', arrival.open)
    keep.set('share', '1')
  }
  if (arrival.fromTemplate) keep.set('from_template', '1')
  const query = keep.toString() ? keep : rememberedListSearch()
  if (agentId && agentId !== NEW_AGENT_ID && !query.has('open')) query.set('open', agentId)
  const text = query.toString()
  return text ? `/agents?${text}` : '/agents'
}

const INDEX_KEY = ['agents-index'] as const
const NOT_SHARED = "That agent isn't shared with you."

const adminInventory = (agentId: string) => `/admin/agents#agent-${encodeURIComponent(agentId)}`

function refusedName(context: PageContext | undefined) {
  return ({ id }: { id: string }) =>
    context?.knowledge.find((source) => source.id === id)?.name ?? ''
}

export function useAgentBuilder(
  api: ApiClient,
  search: BuilderSearch,
  { onCreated }: BuilderOptions = {},
) {
  const client = useMemo(() => agentBuilderApi(api), [api])
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const openId = search.open ?? null
  const creatingNew = !openId && (search.new === true || !!search.template)

  const context = useQuery({
    queryKey: ['agent-builder', 'context', search.template ?? ''],
    queryFn: () => client.context(search.template),
  })
  const loaded = useQuery({
    queryKey: ['agent-builder', 'agent', openId],
    queryFn: async () => parseAgent(await fetchAgentDetail(queryClient, api, openId ?? '')),
    enabled: !!openId,
    retry: false,
  })
  const row = useQuery({
    queryKey: INDEX_KEY,
    queryFn: client.index,
    enabled: !!openId,
    select: (index): IndexRow | null => index.agents.find((entry) => entry.id === openId) ?? null,
  })

  const [agent, setAgent] = useState<BuilderAgent | null>(null)
  const [baseline, setBaseline] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [exitTo, setExitTo] = useState<string | null>(null)
  const creating = useRef<Promise<BuilderAgent | null> | null>(null)
  const createdId = useRef<string | null>(null)
  const handoff = useRef<string | null>(null)
  const lastSaveError = useRef<string | null>(null)

  const latest = useRef({ agent, baseline })
  latest.current = { agent, baseline }

  useEffect(() => {
    if (!openId || !loaded.data) return
    const fetched = loaded.data
    const { agent: held, baseline: agreed } = latest.current
    const editing = held?.id === fetched.id && agreed !== null && snapshot(held) !== agreed
    if (handoff.current === fetched.id && held?.id === fetched.id) {
      handoff.current = null
      return
    }
    if (editing) return
    setAgent(fetched)
    setBaseline(snapshot(fetched))
  }, [openId, loaded.data])

  useEffect(() => {
    if (!creatingNew || !context.data) return
    const prefill = context.data.template_prefill
    const fresh = newAgent(prefill?.fields)
    setAgent(fresh)
    setBaseline(snapshot(fresh))
    if (search.template && !prefill?.fields)
      toast.error(
        `Could not open that template: ${prefill?.error || 'it is not available to you.'}`,
        { timeout: 0 },
      )
  }, [creatingNew, context.data, search.template])

  const bounce = !!search.fromTemplate || (!!search.share && !!openId)
  useEffect(() => {
    if (!bounce && (openId || creatingNew)) return
    window.location.replace(exitAddress(null, search))
  }, [bounce, openId, creatingNew, search])

  useEffect(() => {
    const failure = loaded.error
    if (!openId || !(failure instanceof ApiError) || failure.status !== 404) return
    if (context.data?.viewer.is_admin) {
      window.location.replace(adminInventory(openId))
      return
    }
    flashToast(NOT_SHARED, 'info')
    window.location.replace('/agents')
  }, [openId, loaded.error, context.data])

  const othersAgent = !!loaded.data && !loaded.data.manageable && row.isSuccess && row.data === null
  const toAdminInventory = !!openId && othersAgent && !!context.data?.viewer.is_admin
  useEffect(() => {
    if (!openId || !toAdminInventory) return
    window.location.replace(adminInventory(openId))
  }, [openId, toAdminInventory])

  useEffect(() => {
    if (agent?.is_default) window.location.replace('/chat')
  }, [agent?.is_default])

  useEffect(() => {
    if (!exitTo) return
    void navigate({ href: exitTo, replace: true })
  }, [exitTo, navigate])

  const isNew = agent?.id === NEW_AGENT_ID
  const dirty = !!agent && baseline !== null && snapshot(agent) !== baseline
  const editable = isNew || (row.data?.editable ?? true)

  const apply = (writes: Partial<WorkingCopy>) =>
    setAgent((current) => (current ? { ...current, ...writes } : current))

  const edit = <K extends keyof WorkingCopy>(field: K, value: WorkingCopy[K]) =>
    setAgent((current) => (current ? { ...current, [field]: value } : current))

  const failText = (failure: unknown) =>
    failure instanceof ApiError
      ? saveErrorText(failure.detail, failure.status, refusedName(context.data))
      : failure instanceof Error
        ? failure.message
        : String(failure)

  const refresh = () => queryClient.invalidateQueries({ queryKey: INDEX_KEY })

  const create = (draft: BuilderAgent): Promise<BuilderAgent | null> => {
    if (creating.current) return creating.current
    const sent = snapshot(draft)
    lastSaveError.current = null
    setSaving(true)
    const run = client
      .create(draft, search.template)
      .then((created) => {
        setAgent((current) =>
          current ? { ...current, ...created, ...draftFields(current) } : created,
        )
        setBaseline(sent)
        toast.success(draft.status === 'ready' ? 'Saved and marked ready.' : 'Saved as a draft.')
        return Promise.resolve(onCreated?.(created)).then(() => created)
      })
      .then((created) => {
        createdId.current = created.id
        handoff.current = created.id
        setExitTo(
          `/agents/build?open=${encodeURIComponent(created.id)}${search.tab ? `&tab=${search.tab}` : ''}`,
        )
        return created
      })
      .catch((failure: unknown) => {
        lastSaveError.current = failText(failure)
        toast.error(`Could not save: ${lastSaveError.current}`, { timeout: 0 })
        return null
      })
      .finally(() => {
        creating.current = null
        setSaving(false)
      })
    creating.current = run
    return run
  }

  const save = (draft: BuilderAgent, { quiet = false } = {}): Promise<BuilderAgent | null> => {
    if (draft.id === NEW_AGENT_ID) return create(draft)
    const sent = snapshot(draft)
    lastSaveError.current = null
    setSaving(true)
    return client
      .save(draft)
      .then((updated) => {
        setAgent((current) =>
          current && current.id === draft.id ? { ...current, slug: updated.slug } : current,
        )
        setBaseline(sent)
        document.dispatchEvent(new CustomEvent('agnes:agent-looks-stale'))
        void refresh()
        void queryClient.invalidateQueries({ queryKey: toolsetKey(draft.id) })
        if (!quiet) toast.success(savedToastText(row.data ?? undefined))
        return updated
      })
      .catch((failure: unknown) => {
        lastSaveError.current = failText(failure)
        toast.error(`Could not save: ${lastSaveError.current}`)
        return null
      })
      .finally(() => setSaving(false))
  }

  const toggleStatus = () => {
    if (!agent || saving) return
    const was = agent.status
    const flipped: BuilderAgent = { ...agent, status: was === 'ready' ? 'draft' : 'ready' }
    setAgent(flipped)
    void save(flipped, { quiet: !isNew }).then((saved) => {
      if (!saved) setAgent((current) => (current ? { ...current, status: was } : current))
    })
  }

  const remove = () => {
    if (!agent || isNew) return
    const name = displayName(agent, 'Untitled')
    setDeleting(true)
    client
      .remove(agent.id)
      .then(() => {
        setBaseline(snapshot(agent))
        flashToast(`Deleted “${name}”.`)
        void refresh()
        setExitTo('/agents')
      })
      .catch((failure: unknown) => toast.error(`Could not delete the agent: ${failText(failure)}`))
      .finally(() => setDeleting(false))
  }

  const adoptInstructions = (text: string) => {
    if (!agent) return
    const restored = { ...agent, instructions: text }
    setAgent(restored)
    setBaseline(snapshot(restored))
  }

  const deleteBody = (() => {
    const sharing = row.data?.sharing
    const lose = !sharing ? [] : sharing.visibility === 'workspace' ? ['Everyone'] : sharing.groups
    const lead =
      lose.length > 1
        ? `${lose.slice(0, -1).join(', ')} and ${lose[lose.length - 1]} will lose access. Pending requests are withdrawn. `
        : lose.length === 1
          ? `${lose[0]} will lose access. Pending requests are withdrawn. `
          : sharing?.pending.length
            ? 'Pending requests are withdrawn. '
            : ''
    return `${lead}This can't be undone.`
  })()

  const leaving = toAdminInventory || bounce || !!agent?.is_default
  const failure = context.error ?? loaded.error ?? (openId ? row.error : null)
  const load: BuilderLoad = failure
    ? {
        kind: 'failed',
        error: failure,
        refetch: () =>
          Promise.all([
            ...(context.isError ? [context.refetch()] : []),
            ...(openId && loaded.isError ? [loaded.refetch()] : []),
            ...(openId && row.isError ? [row.refetch()] : []),
          ]),
      }
    : agent &&
        context.data &&
        !leaving &&
        (!openId || (agent.id === openId && (row.isFetched || createdId.current === openId)))
      ? { kind: 'ready', agent, row: row.data ?? null, context: context.data }
      : { kind: 'loading' }

  return {
    load,
    isNew,
    dirty,
    editable,
    saving,
    deleting,
    shared: isShared(row.data ?? undefined),
    readyBlocker: agent ? readyBlocker(agent) : null,
    deleteBody,
    edit,
    apply,
    save: (options?: { quiet?: boolean }) => (agent ? save(agent, options) : Promise.resolve(null)),
    savedToast: () => toast.success(savedToastText(row.data ?? undefined)),
    saveError: () => lastSaveError.current,
    failText,
    toggleStatus,
    remove,
    refreshSharing: refresh,
    adoptInstructions,
    exit: exitAddress(openId, search),
  }
}

function draftFields(agent: BuilderAgent): Partial<BuilderAgent> {
  const { name, role, instructions, tone, greeting, knowledge, plugins, connections, surfaces } =
    agent
  return { name, role, instructions, tone, greeting, knowledge, plugins, connections, surfaces }
}

export type AgentBuilder = ReturnType<typeof useAgentBuilder>
