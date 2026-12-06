import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { toast } from '../../patterns/toast'
import { errorCode, errorStatus, type ChatApi, type ModelOption, type SessionRow } from './api'
import {
  ModelChoiceRefused,
  NOT_SENT,
  cacheIsWarm,
  isRefusal,
  refusalCopy,
  sameModel,
} from './modelChoice'

interface Held {
  chatId: string | null
  option: ModelOption | null
  applied: boolean
}

export const useModelChoice = ({
  client,
  chatId,
  row,
  agentModel,
  lastAnswerAt,
  streaming,
  off,
}: {
  client: ChatApi
  chatId: string | null
  row: SessionRow | undefined
  agentModel: string | null
  lastAnswerAt: string | undefined
  streaming: boolean
  off: boolean
}) => {
  const queryClient = useQueryClient()
  const offered = useQuery({
    queryKey: ['chat', 'models'],
    queryFn: () => client.models(),
    staleTime: 60_000,
  })
  const [held, setHeld] = useState<Held | null>(null)
  const pending = useRef<Held | null>(null)
  const hold = (next: Held | null) => {
    pending.current = next
    setHeld(next)
  }
  const [asking, setAsking] = useState<{ option: ModelOption | null } | null>(null)
  const [made, setMade] = useState<string | null>(null)
  const ended = useRef({ chatId, at: 0 })
  const applying = useRef<{ id: string; done: Promise<void> } | null>(null)
  useEffect(() => {
    if (!streaming) return
    return () => {
      ended.current = { chatId, at: Date.now() }
    }
  }, [streaming, chatId])

  const refuse = (error: unknown) => {
    hold(null)
    toast.error(refusalCopy(errorCode(error)))
  }
  const save = useMutation({
    mutationFn: ({ id, option }: { id: string; option: ModelOption | null }) =>
      client.setModel(id, option),
    meta: { success: { inPlace: true } },
    onMutate: ({ id, option }) => hold({ chatId: id, option, applied: true }),
    onError: refuse,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] }),
  })

  const models =
    offered.data?.choices ??
    offered.data?.models.map((model) => ({ model, provider: null, provider_label: null })) ??
    []
  const failed = offered.isError && offered.data === undefined
  const fresh = chatId === null || (chatId === made && row === undefined)
  const locked = (fresh ? agentModel : row?.agent_model) ?? null
  const eligible = fresh || (row?.surface === 'web' && Boolean(row.agent_id))
  const saved = row?.model
    ? { model: row.model, provider: row.model_provider ?? null, provider_label: null }
    : null
  const selection = held?.chatId === chatId ? held.option : saved
  const legacyOption =
    selection?.provider === null && offered.data?.models.includes(selection.model)
      ? models.find((option) => option.model === selection.model)
      : undefined
  const current =
    locked === null
      ? (models.find((option) => sameModel(option, selection)) ?? legacyOption ?? selection)
      : null
  const lastReplyAt = () =>
    Math.max(
      ended.current.chatId === chatId ? ended.current.at : 0,
      lastAnswerAt ? Date.parse(lastAnswerAt) || 0 : 0,
    )

  return {
    visible: !off && eligible && (models.length > 0 || current !== null || failed),
    failed,
    models,
    current,
    locked,
    saving: save.isPending,
    asking,
    pick: (option: ModelOption | null) => {
      if (sameModel(option, current)) return
      if (chatId === null) {
        hold({ chatId: null, option, applied: false })
        return
      }
      if (cacheIsWarm(lastReplyAt(), Date.now(), offered.data?.cache_seconds ?? 0)) {
        setAsking({ option })
        return
      }
      save.mutate({ id: chatId, option })
    },
    confirm: () => {
      if (asking && chatId) save.mutate({ id: chatId, option: asking.option })
      setAsking(null)
    },
    cancel: () => setAsking(null),
    adopt: (id: string) => {
      const waiting = pending.current
      if (waiting?.chatId === null) hold({ ...waiting, chatId: id })
      setMade(id)
      void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
    },
    apply: (id: string): Promise<void> => {
      if (applying.current?.id === id) return applying.current.done
      const waiting = pending.current
      if (!waiting || waiting.applied || waiting.option === null || waiting.chatId !== id)
        return Promise.resolve()
      if (locked !== null) {
        hold(null)
        return Promise.resolve()
      }
      const option = waiting.option
      const done = client
        .setModel(id, option)
        .then(() => hold({ chatId: id, option, applied: true }))
        .catch((error: unknown) => {
          applying.current = null
          if ([401, 403].includes(errorStatus(error))) throw error
          const code = errorCode(error)
          hold(isRefusal(code) ? null : { chatId: id, option, applied: false })
          toast.error(`${refusalCopy(code)} ${NOT_SENT}`)
          throw new ModelChoiceRefused()
        })
        .finally(() => queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] }))
      applying.current = { id, done }
      return done
    },
  }
}

export type ModelChoice = ReturnType<typeof useModelChoice>
