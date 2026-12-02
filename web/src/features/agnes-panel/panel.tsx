import { ButtonInline, ContextChip } from '@keboola/design'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView, type ViewerPanel } from '../../patterns'
import { AskThreadView, OpenInChat } from '../ask-dock/AskAnswerCard'
import { AskComposer } from '../ask-dock/AskComposer'
import {
  isBusy,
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
  editing: boolean
  copyBase: number | null
  copyRow?: ReactNode
  outcomes?: Readonly<Record<string, string>>
  passage: AgnesPassage | null
  onClearPassage: () => void
  answerExtra?: (answer: AskAnswer, thread: AskThread) => ReactNode
  onTurnDone?: (turn: AskTurn) => void
  onTool?: (tool: string) => void
  beforeAsk?: () => Promise<boolean>
  held?: boolean
  footerExtra?: ReactNode
}

export interface AgnesPanel {
  on: boolean
  thread: AskThread
  panel: ViewerPanel | null
  focus: () => void
  busy: boolean
  send: (question: string, about?: AgnesPassage | null) => Promise<boolean>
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
    editing,
    copyBase,
    copyRow,
    outcomes,
    passage,
    onClearPassage,
    answerExtra,
    onTurnDone,
    onTool,
    beforeAsk,
    held = false,
    footerExtra,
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
    onTool,
  })
  const [focusKey, setFocusKey] = useState(0)
  const focus = useCallback(() => setFocusKey((k) => k + 1), [])
  const busy = held || isBusy(thread.answer)
  const [queued, setQueued] = useState<{ question: string; about: AgnesPassage | null } | null>(
    null,
  )
  const send = async (question: string, about: AgnesPassage | null = passage) => {
    if (!on) return false
    if (busy) {
      setQueued({ question, about })
      if (about && about === passage) onClearPassage()
      return true
    }
    if (beforeAsk && !(await beforeAsk())) return false
    const selection =
      about && version !== null ? withTarget({ ...about }, { ref: id, version }) : undefined
    void thread.ask(question, selection ? { selection } : undefined)
    if (about && about === passage) onClearPassage()
    return true
  }
  const sendRef = useRef(send)
  sendRef.current = send
  useEffect(() => {
    if (busy || !queued) return
    setQueued(null)
    void sendRef.current(queued.question, queued.about)
  }, [busy, queued])
  if (!on) return { on, thread, panel: null, focus, busy, send }
  const ask = (question: string) => (beforeAsk ? send(question) : void send(question))
  const waiting = queued ? (
    <p className="ask-answer__note" role="status">
      {held
        ? `${brand} is still making the last change. Your message is sent when it’s done.`
        : `${brand} is still answering. Your message is sent when it’s done.`}{' '}
      <ButtonInline onClick={() => setQueued(null)}>Don’t send</ButtonInline>
    </p>
  ) : null
  const chips = (
    <div className="ask-panel__chips">
      <ContextChip
        label={
          copyBase !== null
            ? 'This page, with your unpublished changes'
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
  const said = thread.answer ? [...thread.history, thread.answer] : thread.history
  const fold = outcomes
    ? said.reduce((last, answer, i) => (answer.turnId && outcomes[answer.turnId] ? i + 1 : last), 0)
    : 0
  const fresh = fold === said.length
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
    busy,
    send,
    panel: {
      value: AGNES_PANEL,
      label: brand,
      body: talking ? (
        <>
          <AskThreadView
            thread={thread}
            brand={brand}
            extra={answerExtra ? (answer) => answerExtra(answer, thread) : undefined}
            after={outcomes ? outcome : undefined}
            fold={fold}
          />
          {fresh && (
            <p className="ask-panel__intro">
              {editing
                ? 'Ask a question or describe a change. Changes stay private until you publish.'
                : `Ask ${brand} about this page.`}
            </p>
          )}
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
            passage && editing
              ? 'Ask about this passage or describe a change'
              : talking
                ? 'Ask a follow-up'
                : editing
                  ? 'Ask or describe a change'
                  : 'Ask about this page'
          }
          ideas={ideas}
          focusKey={focusKey}
          queue
          above={
            copyRow || waiting ? (
              <>
                {copyRow}
                {waiting}
              </>
            ) : undefined
          }
          context={chips}
          footer={
            thread.chatId || footerExtra ? (
              <div className="ask-panel__foot">
                {thread.chatId && <OpenInChat chatId={thread.chatId} />}
                {footerExtra}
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

function storedOutcomes(id: string, key = OUTCOMES_KEY): Record<string, string> {
  try {
    const raw = window.localStorage.getItem(key(id))
    const parsed: unknown = raw ? JSON.parse(raw) : null
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string>) : {}
  } catch {
    return {}
  }
}

function scrollBox(el: HTMLElement | null): HTMLElement | null {
  for (let at = el?.parentElement ?? null; at; at = at.parentElement) {
    const overflow = window.getComputedStyle(at).overflowY
    if (overflow === 'auto' || overflow === 'scroll') return at
  }
  return null
}

const PINNED_SLACK = 24

export function ThreadEnd({ follow }: { follow: string }) {
  const end = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
    pinned.current = true
  }, [follow])
  useEffect(() => {
    const el = end.current
    const box = scrollBox(el)
    if (!el || !box || typeof ResizeObserver === 'undefined') return
    const onScroll = () => {
      pinned.current = box.scrollHeight - box.scrollTop - box.clientHeight < PINNED_SLACK
    }
    const follow = () => {
      if (pinned.current) box.scrollTop = box.scrollHeight
    }
    const watch = new ResizeObserver(follow)
    watch.observe(box)
    const grown = typeof MutationObserver === 'undefined' ? null : new MutationObserver(follow)
    grown?.observe(box, { childList: true, subtree: true })
    box.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      watch.disconnect()
      grown?.disconnect()
      box.removeEventListener('scroll', onScroll)
    }
  }, [])
  return <div ref={end} aria-hidden />
}

export function lastTurnId(thread: AskThread): string | null {
  return thread.answer?.turnId ?? thread.history.at(-1)?.turnId ?? null
}

export function useAgnesOutcomes(id: string) {
  const [outcomes, setOutcomes] = useState(() => storedOutcomes(id))
  const [fates, setFates] = useState(() => storedOutcomes(id, FATES_KEY))
  const record = useCallback(
    (turnId: string | null, text: string) => {
      if (!turnId) return
      setOutcomes((prev) => stored(OUTCOMES_KEY(id), { ...prev, [turnId]: text }))
    },
    [id],
  )
  const recordFates = useCallback(
    (byTurn: Readonly<Record<string, string>>) => {
      if (Object.keys(byTurn).length === 0) return
      setFates((prev) => stored(FATES_KEY(id), { ...prev, ...byTurn }))
    },
    [id],
  )
  return { outcomes, record, fates, recordFates }
}

const FATES_KEY = (id: string) => `artifact-viewer:agnes-fates:${id}`

function stored(key: string, next: Record<string, string>): Record<string, string> {
  try {
    window.localStorage.setItem(key, JSON.stringify(next))
  } catch {
    return next
  }
  return next
}

const OPEN_KEY = (id: string) => `artifact-viewer:agnes-open:${id}`

export function rememberAgnesOpen(id: string, open: boolean) {
  try {
    if (open) window.sessionStorage.setItem(OPEN_KEY(id), '1')
    else window.sessionStorage.removeItem(OPEN_KEY(id))
  } catch {
    return
  }
}

export function agnesWasOpen(id: string): boolean {
  try {
    return window.sessionStorage.getItem(OPEN_KEY(id)) === '1'
  } catch {
    return false
  }
}

export function useFocusBackToAgnes(open: boolean, closed: boolean) {
  const was = useRef(open)
  useEffect(() => {
    const back = was.current && !open && closed
    was.current = open
    if (!back) return
    const active = document.activeElement
    if (
      active instanceof HTMLElement &&
      active.closest('input, textarea, [contenteditable="true"]')
    )
      return
    document.querySelector<HTMLElement>('.record-bar .agnes-ai-pill')?.focus()
  }, [open, closed])
}
