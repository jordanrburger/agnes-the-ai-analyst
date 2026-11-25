import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { toast } from '../../patterns/toast'
import { errorCode, errorStatus, type ChatApi, type SessionRow } from './api'
import { ModelChoiceRefused, NOT_SENT, cacheIsWarm, isRefusal, refusalCopy } from './modelChoice'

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
  const pending = useRef<Held | null>(null)
  const hold = (next: Held | null) => {
    pending.current = next
    setHeld(next)
  }
  const [asking, setAsking] = useState<{ model: string | null } | null>(null)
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
    mutationFn: ({ id, model }: { id: string; model: string | null }) => client.setModel(id, model),
    meta: { success: { inPlace: true } },
    onMutate: ({ id, model }) => hold({ chatId: id, model, applied: true }),
    onError: refuse,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] }),
  })

  const models = offered.data?.models ?? []
  const failed = offered.isError && offered.data === undefined
  const fresh = chatId === null || (chatId === made && row === undefined)
  const locked = (fresh ? agentModel : row?.agent_model) ?? null
  const eligible = fresh || (row?.surface === 'web' && Boolean(row.agent_id))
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
    visible: !off && eligible && (models.length > 0 || failed),
    failed,
    models,
    current,
    locked,
    saving: save.isPending,
    asking,
    pick: (model: string | null) => {
      if (model === current) return
      if (chatId === null) {
        hold({ chatId: null, model, applied: false })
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
    adopt: (id: string) => {
      const waiting = pending.current
      if (waiting?.chatId === null) hold({ ...waiting, chatId: id })
      setMade(id)
      void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
    },
    apply: (id: string): Promise<void> => {
      if (applying.current?.id === id) return applying.current.done
      const waiting = pending.current
      if (!waiting || waiting.applied || waiting.model === null || waiting.chatId !== id)
        return Promise.resolve()
      if (locked !== null) {
        hold(null)
        return Promise.resolve()
      }
      const model = waiting.model
      const done = client
        .setModel(id, model)
        .then(() => hold({ chatId: id, model, applied: true }))
        .catch((error: unknown) => {
          applying.current = null
          if ([401, 403].includes(errorStatus(error))) throw error
          const code = errorCode(error)
          hold(isRefusal(code) ? null : { chatId: id, model, applied: false })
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
