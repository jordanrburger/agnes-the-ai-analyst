import { ContextChip } from '@keboola/design'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView, type ViewerPanel } from '../../patterns'
import { AskThreadView, OpenInChat } from '../ask-dock/AskAnswerCard'
import { AskComposer } from '../ask-dock/AskComposer'
import {
  useAskThread,
  type AskAnswer,
  type AskThread,
  type AskTurn,
} from '../ask-dock/useAskThread'
import { errorStatus, type ChatApi } from '../chat/api'
import { withTarget } from '../chat/artifactSelection'

export const AGNES_PANEL = 'agnes'

export interface AgnesPassage {
  exact: string
  prefix: string
  suffix: string
}

export interface AgnesPanelOptions {
  id: string
  on: boolean
  active: boolean
  brand: string
  ideas: readonly string[]
  version: number | null
  canEdit: boolean
  editing: boolean
  copyBase: number | null
  copyRow?: ReactNode
  outcomes?: Readonly<Record<string, string>>
  passage: AgnesPassage | null
  onClearPassage: () => void
  answerExtra?: (answer: AskAnswer, thread: AskThread) => ReactNode
  onTurnDone?: (turn: AskTurn) => void
}

export interface AgnesPanel {
  on: boolean
  thread: AskThread
  panel: ViewerPanel | null
  focus: () => void
}

export const boundConversation = async (client: ChatApi, id: string): Promise<string | null> => {
  const rows = await client.discussSessions(id)
  const row = rows.find((candidate) => candidate.artifact_chat?.bound === true)
  return row && !row.artifact_chat?.refused ? row.id : null
}

export function useAgnesPanel(
  api: ApiClient,
  {
    id,
    on,
    active,
    brand,
    ideas,
    version,
    canEdit,
    editing,
    copyBase,
    copyRow,
    outcomes,
    passage,
    onClearPassage,
    answerExtra,
    onTurnDone,
  }: AgnesPanelOptions,
): AgnesPanel {
  const [engaged, setEngaged] = useState(active)
  if (active && !engaged) setEngaged(true)
  const thread = useAskThread(api, {
    scope: on && engaged ? id : undefined,
    resume: (client) => boundConversation(client, id),
    start: (client) =>
      client.createDiscuss(id, true).catch((error: unknown) => {
        if (errorStatus(error) === 501) return client.createDiscuss(id, false)
        throw error
      }),
    onDone: onTurnDone,
  })
  const [focusKey, setFocusKey] = useState(0)
  const focus = useCallback(() => setFocusKey((k) => k + 1), [])
  if (!on) return { on, thread, panel: null, focus }
  const ask = (question: string) => {
    const selection =
      passage && version !== null ? withTarget({ ...passage }, { ref: id, version }) : undefined
    void thread.ask(question, selection ? { selection } : undefined)
    if (passage) onClearPassage()
  }
  const chips = (
    <div className="ask-panel__chips">
      <ContextChip
        label={
          copyBase !== null
            ? `Your changes (from v${copyBase})`
            : version !== null
              ? `This page · v${version}`
              : 'This page'
        }
      />
      {passage && (
        <ContextChip label="Selected" excerpt={passage.exact} onRemove={onClearPassage} />
      )}
    </div>
  )
  const talking = thread.answer !== null || thread.history.length > 0
  const outcome = (answer: AskAnswer) => {
    const text = answer.turnId ? outcomes?.[answer.turnId] : undefined
    return text ? (
      <p className="ask-thread__mark" role="note">
        {text}
      </p>
    ) : null
  }
  return {
    on,
    thread,
    focus,
    panel: {
      value: AGNES_PANEL,
      label: brand,
      body: talking ? (
        <>
          <AskThreadView
            thread={thread}
            brand={brand}
            extra={canEdit && answerExtra ? (answer) => answerExtra(answer, thread) : undefined}
            after={outcomes ? outcome : undefined}
          />
          <ThreadEnd
            follow={`${thread.history.length}:${thread.answer?.text.length ?? 0}:${thread.answer?.status ?? ''}`}
          />
        </>
      ) : thread.resuming ? (
        <StateView state="loading" size="inline" message="Loading your conversation" />
      ) : (
        <p className="ask-panel__intro">
          {editing
            ? 'Ask a question or describe a change. Changes stay private until you publish.'
            : `Ask ${brand} about this page.`}
        </p>
      ),
      footer: (
        <AskComposer
          thread={thread}
          label={
            talking
              ? 'Ask a follow-up'
              : editing
                ? 'Ask or describe a change'
                : 'Ask about this page'
          }
          ideas={ideas}
          focusKey={focusKey}
          above={
            copyRow ? (
              <>
                {copyRow}
                {chips}
              </>
            ) : (
              chips
            )
          }
          footer={
            thread.chatId ? (
              <div className="ask-panel__foot">
                <OpenInChat chatId={thread.chatId} />
              </div>
            ) : undefined
          }
          onAsk={ask}
        />
      ),
    },
  }
}

const OUTCOMES_KEY = (id: string) => `artifact-viewer:agnes-outcomes:${id}`

function storedOutcomes(id: string): Record<string, string> {
  try {
    const raw = window.localStorage.getItem(OUTCOMES_KEY(id))
    const parsed: unknown = raw ? JSON.parse(raw) : null
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string>) : {}
  } catch {
    return {}
  }
}

function ThreadEnd({ follow }: { follow: string }) {
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [follow])
  return <div ref={end} aria-hidden />
}

export function lastTurnId(thread: AskThread): string | null {
  return thread.answer?.turnId ?? thread.history.at(-1)?.turnId ?? null
}

export function useAgnesOutcomes(id: string) {
  const [outcomes, setOutcomes] = useState(() => storedOutcomes(id))
  const record = useCallback(
    (turnId: string | null, text: string) => {
      if (!turnId) return
      setOutcomes((prev) => {
        const next = { ...prev, [turnId]: text }
        try {
          window.localStorage.setItem(OUTCOMES_KEY(id), JSON.stringify(next))
        } catch {
          return next
        }
        return next
      })
    },
    [id],
  )
  return { outcomes, record }
}
