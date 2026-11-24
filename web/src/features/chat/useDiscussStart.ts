import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import type { DockTarget } from './artifactTarget'
import { ArtifactCallError, artifactsApi, bodyMessage } from './artifactsApi'
import {
  chatErrorTone,
  actionStartMessage,
  artifactStartMessage,
  dataAppStartMessage,
} from './errorCopy'
import { errorCode, errorStatus, type ChatApi, type SessionRow } from './api'
import { intentKey, type DiscussIntent } from './discussLink'
import { loadFoldPrefill } from './foldComment'
import type { NoticeTone } from './model'
import type { PrefillSpec } from './useDiscussPrefill'

const CONFLICT_COPY =
  'This link mixes a report action with another conversation, so nothing was opened. Open the action from the report again.'
const LEGACY_BUSY = 'An answer is still being written. Try again once it has finished.'
const LEGACY_FAILED = 'This conversation could not be continued in a new chat.'

interface Failure {
  status: number
  code: string
  message: string
  hint: string
}

const failureOf = (error: unknown): Failure => {
  if (error instanceof ArtifactCallError) {
    return { status: error.status, code: error.code, message: error.message, hint: error.hint }
  }
  if (error instanceof ApiError) {
    const said = bodyMessage(error.detail)
    return {
      status: error.status,
      code: errorCode(error),
      message: error.message,
      hint: said.hint,
    }
  }
  return { status: 0, code: '', message: '', hint: '' }
}

const toneToast = (tone: NoticeTone, text: string) => {
  if (tone === 'warn') toast.warning(text)
  else if (tone === 'info') toast.info(text)
  else toast.error(text)
}

export interface DiscussStartOptions {
  api: ApiClient
  client: ChatApi
  brand: string
  intent: DiscussIntent
  onOpen: (chatId: string) => void
  onClearLink: () => void
  onNewChat: () => void
  pin: (chatId: string, version: number) => void
  queue: (spec: PrefillSpec, gen: number) => void
  generation: () => number
}

export const useDiscussStart = ({
  api,
  client,
  brand,
  intent,
  onOpen,
  onClearLink,
  onNewChat,
  pin,
  queue,
  generation,
}: DiscussStartOptions) => {
  const queryClient = useQueryClient()
  const artifacts = useMemo(() => artifactsApi(api), [api])
  const handled = useRef<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [continuing, setContinuing] = useState(false)
  const live = useRef({ onOpen, onClearLink, pin, queue, generation })

  useEffect(() => {
    live.current = { onOpen, onClearLink, pin, queue, generation }
  })

  const open = async (chatId: string, row?: SessionRow) => {
    await queryClient
      .fetchQuery({
        queryKey: ['chat', 'sessions'],
        queryFn: () => client.sessions(),
        staleTime: 0,
      })
      .catch(() => undefined)
    if (row) {
      queryClient.setQueryData<SessionRow[]>(['chat', 'sessions'], (rows) =>
        rows && !rows.some((known) => known.id === row.id) ? [row, ...rows] : rows,
      )
    }
    live.current.onOpen(chatId)
  }

  const createBound = async (ref: string, ask: boolean, version: number | null) => {
    const created = await client.createDiscuss(ref, ask).catch((error: unknown) => {
      if (ask && errorStatus(error) === 501) return client.createDiscuss(ref, false)
      throw error
    })
    if (version) live.current.pin(created.id, version)
    await open(created.id)
    return created.id
  }

  const adoptOrCreate = async (ref: string, fresh: boolean, version: number | null) => {
    const rows = fresh
      ? []
      : await client.discussSessions(ref).catch((error: unknown) => {
          if (errorStatus(error) === 401) throw error
          return []
        })
    const row = rows.find((candidate) => candidate.artifact_chat?.bound === true)
    if (row && !row.artifact_chat?.refused) {
      if (version) live.current.pin(row.id, version)
      await open(row.id, row)
      return { id: row.id, created: false }
    }
    return { id: await createBound(ref, true, version), created: true }
  }

  const startFresh = async (ref: string) => {
    const gen = live.current.generation()
    const id = await createBound(ref, true, null)
    live.current.queue({ kind: 'starter', chatId: id }, gen)
    return id
  }

  const failArtifact = (error: unknown) => {
    const failure = failureOf(error)
    toneToast(
      chatErrorTone(failure.message, failure.code),
      artifactStartMessage(brand, failure.code, failure.message),
    )
  }

  useEffect(() => {
    const key = intentKey(intent)
    if (key === null || intent.kind === 'none') {
      handled.current = null
      return
    }
    if (handled.current === key) return
    handled.current = key
    const gen = live.current.generation()
    if (intent.kind === 'conflict') {
      toast.warning(CONFLICT_COPY)
      live.current.onClearLink()
      return
    }
    if (intent.kind === 'artifact') {
      const folded = intent.comment
        ? loadFoldPrefill(artifacts, intent.artifact, intent.comment)
        : Promise.resolve(null)
      const opened = intent.ask
        ? adoptOrCreate(intent.artifact, intent.comment !== null, intent.version)
        : createBound(intent.artifact, false, intent.version).then((id) => ({ id, created: true }))
      Promise.all([opened, folded]).then(
        ([result, fold]) => {
          if (!result.created) return
          live.current.queue(
            fold
              ? { kind: 'fold', chatId: result.id, text: fold.text, label: fold.label }
              : { kind: 'starter', chatId: result.id },
            gen,
          )
        },
        (error: unknown) => {
          failArtifact(error)
          live.current.onClearLink()
        },
      )
      return
    }
    if (intent.kind === 'data_app') {
      client
        .createDataAppDiscuss(intent.slug)
        .then((created) => {
          if (created.subject) {
            queryClient.setQueryData(['chat', 'created-subject', created.id], created.subject)
          }
          return open(created.id)
        })
        .catch((error: unknown) => {
          const failure = failureOf(error)
          toneToast(
            chatErrorTone(failure.message, failure.code),
            dataAppStartMessage(brand, failure.code, failure.message),
          )
          live.current.onClearLink()
        })
      return
    }
    const ref = { artifact: intent.artifact, action: intent.action, preview: intent.preview }
    artifacts
      .actionPreview(ref)
      .then(async (preview) => {
        const created = await client.createForAction(ref)
        const agent = preview.agent
        const named = agent && (agent.name ?? agent.id)
        if (preview.task) {
          live.current.queue(
            {
              kind: 'action',
              chatId: created.id,
              text: preview.task,
              label: preview.action_label || preview.action_id,
              agent: typeof named === 'string' ? named : '',
            },
            gen,
          )
        }
        await open(created.id)
      })
      .catch((error: unknown) => {
        const failure = failureOf(error)
        toneToast(
          chatErrorTone(failure.message, failure.code),
          actionStartMessage(brand, failure.code, failure),
        )
        live.current.onClearLink()
      })
  })

  const newConversation = (target: DockTarget | null) => {
    if (!target || starting) return
    setStarting(true)
    startFresh(target.ref)
      .catch(failArtifact)
      .finally(() => setStarting(false))
  }

  const closedRestart = (target: DockTarget | null) => {
    if (!target) {
      onNewChat()
      return
    }
    startFresh(target.ref).catch(failArtifact)
  }

  const continueLegacy = (chatId: string) => {
    if (continuing) return
    setContinuing(true)
    client
      .openInFullChat(chatId)
      .then(
        (copied) => open(copied.id),
        (error: unknown) =>
          toast.error(errorCode(error) === 'companion_busy' ? LEGACY_BUSY : LEGACY_FAILED),
      )
      .finally(() => setContinuing(false))
  }

  return { starting, continuing, newConversation, closedRestart, continueLegacy }
}
