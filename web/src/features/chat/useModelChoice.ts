import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { toast } from '../../patterns/toast'
import { errorCode, type ChatApi, type SessionRow } from './api'
import { ModelChoiceRefused, cacheIsWarm, isRefusal, refusalCopy } from './modelChoice'

interface Held {
  chatId: string | null
  model: string | null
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
  const [asking, setAsking] = useState<{ model: string | null } | null>(null)
  const ended = useRef({ chatId, at: 0 })
  useEffect(() => {
    if (!streaming) return
    return () => {
      ended.current = { chatId, at: Date.now() }
    }
  }, [streaming, chatId])

  const refuse = (error: unknown) => {
    setHeld(null)
    toast.error(refusalCopy(errorCode(error)))
  }
  const save = useMutation({
    mutationFn: ({ id, model }: { id: string; model: string | null }) => client.setModel(id, model),
    meta: { success: { inPlace: true } },
    onMutate: ({ id, model }) => setHeld({ chatId: id, model, applied: true }),
    onError: refuse,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] }),
  })

  const models = offered.data?.models ?? []
  const locked = (chatId === null ? agentModel : row?.agent_model) ?? null
  const eligible = chatId === null || (row?.surface === 'web' && Boolean(row.agent_id))
  const current =
    locked === null && held?.chatId === chatId
      ? held.model
      : locked === null
        ? (row?.model ?? null)
        : null
  const lastReplyAt = () =>
    Math.max(
      ended.current.chatId === chatId ? ended.current.at : 0,
      lastAnswerAt ? Date.parse(lastAnswerAt) || 0 : 0,
    )

  return {
    visible: !off && eligible && (models.length > 0 || offered.isError),
    failed: offered.isError,
    models,
    current,
    locked,
    saving: save.isPending,
    asking,
    pick: (model: string | null) => {
      if (model === current) return
      if (chatId === null) {
        setHeld({ chatId: null, model, applied: false })
        return
      }
      if (cacheIsWarm(lastReplyAt(), Date.now(), offered.data?.cache_seconds ?? 0)) {
        setAsking({ model })
        return
      }
      save.mutate({ id: chatId, model })
    },
    confirm: () => {
      if (asking && chatId) save.mutate({ id: chatId, model: asking.model })
      setAsking(null)
    },
    cancel: () => setAsking(null),
    apply: async (id: string) => {
      if (!held || held.applied || held.model === null) return
      if (held.chatId !== null && held.chatId !== id) return
      const model = held.model
      try {
        await client.setModel(id, model)
        setHeld({ chatId: id, model, applied: true })
      } catch (error) {
        const code = errorCode(error)
        setHeld(isRefusal(code) ? null : { chatId: id, model, applied: false })
        toast.error(refusalCopy(code))
        throw new ModelChoiceRefused()
      } finally {
        void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
      }
    },
  }
}

export type ModelChoice = ReturnType<typeof useModelChoice>
