import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  ACTION_POLICY_MESSAGES,
  buildView,
  carryDrafts,
  compose,
  parsePolicy,
  parseWarnings,
  viewShape,
  type Policy,
  type PolicyView,
} from './actionPolicyModel'
import { errorCode, type FailedSection } from '../agent-settings/autonomyModel'
import { fetchAgentDetail } from '../agents-list/agentQueries'
import { moreApi } from '../agent-settings/moreApi'
import { voiceBody, voiceError, voiceFormOf, voicePending, type VoiceForm } from './voiceModel'

export const moreKey = (agentId: string, part: string) =>
  ['agent-builder', 'more', agentId, part] as const

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

function policyError(failure: unknown): string {
  if (failure instanceof ApiError) {
    const code = errorCode(failure)
    if (failure.status === 501 || code === 'requires_postgres_backend')
      return ACTION_POLICY_MESSAGES.requires_postgres_backend ?? ''
    const detail = failure.detail
    if (isRecord(detail) && typeof detail.message === 'string' && detail.message)
      return detail.message
    const mapped = ACTION_POLICY_MESSAGES[code]
    if (mapped) return mapped
  }
  return 'Something went wrong. Try again.'
}

function useVoice(client: ReturnType<typeof moreApi>, agentId: string, enabled: boolean) {
  const queryClient = useQueryClient()
  const settings = useQuery({
    queryKey: moreKey(agentId, 'voice'),
    queryFn: () => client.voice(agentId),
    enabled,
    retry: false,
  })
  const [form, setForm] = useState<{ id: string; form: VoiceForm } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const saved = settings.data
  const current = form?.id === agentId ? form.form : saved ? voiceFormOf(saved) : null
  const dirty = !!saved && !!current && voicePending(current, saved)
  const hidden = settings.error instanceof ApiError && settings.error.status === 404
  const save = async (): Promise<boolean> => {
    if (!current) return true
    setBusy(true)
    setError('')
    try {
      const fresh = await client.saveVoice(agentId, voiceBody(current))
      queryClient.setQueryData(moreKey(agentId, 'voice'), fresh)
      setForm(null)
      return true
    } catch (failure) {
      setError(voiceError(failure, 'invalid_voice_settings'))
      return false
    } finally {
      setBusy(false)
    }
  }
  return {
    settings: saved,
    loadError: settings.error && !hidden ? voiceError(settings.error) : '',
    loading: enabled && settings.isPending,
    hidden,
    form: current,
    dirty,
    busy,
    error,
    setForm: (next: VoiceForm) => {
      setForm({ id: agentId, form: next })
    },
    revert: () => {
      setForm(null)
      setError('')
    },
    save,
  }
}

function useActionPolicy(
  api: ApiClient,
  client: ReturnType<typeof moreApi>,
  agentId: string,
  enabled: boolean,
) {
  const queryClient = useQueryClient()
  const loaded = useQuery({
    queryKey: moreKey(agentId, 'action-policy'),
    queryFn: async () => {
      const [agent, tools] = await Promise.all([
        fetchAgentDetail(queryClient, api, agentId),
        client.actionTools(agentId),
      ])
      return { policy: parsePolicy(isRecord(agent) ? agent.action_policy : null), tools }
    },
    enabled,
    retry: false,
  })
  const [draft, setDraft] = useState<{ id: string; view: PolicyView } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [warnings, setWarnings] = useState<string[]>([])
  const [query, setQuery] = useState('')
  const base = useMemo(
    () => (loaded.data ? buildView(loaded.data.policy, loaded.data.tools) : null),
    [loaded.data],
  )
  const view = draft?.id === agentId ? draft.view : base
  const dirty = !!view && !!base && viewShape(view) !== viewShape(base)
  const saved: Policy = loaded.data?.policy ?? {}
  const save = async (): Promise<boolean> => {
    if (!view) return true
    const composed = compose(view, saved)
    if (composed.error !== undefined) {
      setError(composed.error)
      return false
    }
    setBusy(true)
    setError('')
    setWarnings([])
    try {
      const result = await client.saveActionPolicy(agentId, composed.policy)
      const policy = parsePolicy(isRecord(result) ? result.action_policy : null)
      queryClient.setQueryData(moreKey(agentId, 'action-policy'), {
        policy,
        tools: loaded.data?.tools ?? [],
      })
      setDraft(null)
      setWarnings(parseWarnings(isRecord(result) ? result.action_policy_warnings : null))
      return true
    } catch (failure) {
      setError(policyError(failure))
      return false
    } finally {
      setBusy(false)
    }
  }
  const reloadTools = async () => {
    if (!loaded.data || busy) return
    setBusy(true)
    try {
      const tools = await client.actionTools(agentId)
      const pending = view ? compose(view, saved) : null
      const next = buildView(pending?.policy ?? saved, tools)
      queryClient.setQueryData(moreKey(agentId, 'action-policy'), { policy: saved, tools })
      if (dirty && view)
        setDraft({ id: agentId, view: pending?.policy ? next : carryDrafts(view, next, saved) })
    } catch {
      return
    } finally {
      setBusy(false)
    }
  }
  return {
    view,
    loadError: loaded.error ? policyError(loaded.error) : '',
    loading: enabled && loaded.isPending,
    dirty,
    saved,
    busy,
    error,
    warnings,
    query,
    setQuery,
    edit: (next: PolicyView) => {
      setDraft({ id: agentId, view: next })
      setError('')
    },
    revert: () => {
      setDraft(null)
      setError('')
    },
    save,
    reloadTools,
  }
}

export function useMoreWork(api: ApiClient, agentId: string | null, voiceOn: boolean) {
  const client = useMemo(() => moreApi(api), [api])
  const id = agentId ?? ''
  const voice = useVoice(client, id, !!agentId && voiceOn)
  const policy = useActionPolicy(api, client, id, !!agentId)
  const pending: FailedSection[] = [
    ...(policy.dirty ? [{ key: 'actionpolicy', title: 'Action policy' }] : []),
    ...(voice.dirty ? [{ key: 'voice', title: 'Calls' }] : []),
  ]
  const commit = async (): Promise<FailedSection[]> => {
    const failed: FailedSection[] = []
    if (policy.dirty && !(await policy.save()))
      failed.push({ key: 'actionpolicy', title: 'Action policy' })
    if (voice.dirty && !(await voice.save())) failed.push({ key: 'voice', title: 'Calls' })
    return failed
  }
  return { client, voice, policy, pending, commit }
}

export type MoreWork = ReturnType<typeof useMoreWork>
