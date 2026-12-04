import { useEffect, useRef, useState } from 'react'
import type { ServerFrame } from '../../api/chatFrames'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { currentBrand } from '../../brand'
import { browserSocket, chatApi, type ChatApi } from '../chat/api'
import type { ApprovalCard, ApprovalChoice, CreatedSession, HistoryMessage } from '../chat/model'
import {
  createChatStream,
  type ChatStream,
  type OpenSocket,
  type SendContext,
} from '../chat/stream'
import { chatErrorCopy, chatErrorRetryable } from '../chat/errorCopy'
import { approvalCard } from '../chat/transcriptReducer'
import { userBlocks } from '../chat/userBlocks'

export type AskAnswerStatus = 'starting' | 'working' | 'writing' | 'done' | 'failed'

export interface AskAnswer {
  question: string
  quote?: string | null
  text: string
  status: AskAnswerStatus
  note: string
  chatId: string | null
  turnId: string | null
  error: string | null
  retryable?: boolean
  approval: ApprovalCard | null
}

export interface AskTurn {
  chatId: string
  turnId: string | null
}

export interface AskThreadOptions {
  scope?: string
  start?: (client: ChatApi) => Promise<CreatedSession>
  resume?: (client: ChatApi) => Promise<string | null>
  onDone?: (turn: AskTurn) => void
  onTool?: (tool: string) => void
  socket?: OpenSocket
}

const toolNote = (tool: string) =>
  tool.includes('artifact_edit')
    ? 'Changing the page'
    : tool.includes('artifact_')
      ? 'Reading the page'
      : tool.startsWith('graph')
        ? 'Reading the Brain'
        : tool.includes('query') || tool.includes('sql')
          ? 'Checking the data'
          : tool.includes('metric') || tool.includes('glossary')
            ? 'Reading definitions'
            : 'Looking it up'

const finished = (
  question: string,
  text: string,
  chatId: string,
  turnId: string | null,
  quote: string | null = null,
): AskAnswer => ({
  question,
  quote,
  text,
  status: 'done',
  note: '',
  chatId,
  turnId,
  error: null,
  approval: null,
})

export function answersFrom(chatId: string, messages: readonly HistoryMessage[]): AskAnswer[] {
  const out: AskAnswer[] = []
  let open: AskAnswer | null = null
  for (const message of messages) {
    const content = typeof message.content === 'string' ? message.content : ''
    if (message.role === 'user') {
      if (open && (open.text || open.status === 'failed')) out.push(open)
      const blocks = quotedInline(userBlocks(content))
      open = finished(blocks.question, '', chatId, message.turn_id ?? null, blocks.quote)
    } else if (message.role === 'assistant' && open) {
      open.text = open.text ? `${open.text}\n\n${content}` : content
      open.turnId = open.turnId ?? message.turn_id ?? null
      const failure = turnFailure(message)
      if (failure) Object.assign(open, failure)
    }
  }
  if (open && (open.text || open.status === 'failed')) out.push(open)
  return out
}

function turnFailure(message: HistoryMessage): Partial<AskAnswer> | null {
  const marker = message.tool_calls?.find(
    (call) => call.interrupted === true && call.reason !== 'stopped_by_user',
  )
  if (!marker) return null
  const field = (key: string) => {
    const value = (marker as Record<string, unknown>)[key]
    return typeof value === 'string' ? value : ''
  }
  const kind = field('error_kind') || (marker.reason ?? '')
  return { status: 'failed', ...failureOf(field('error_message'), kind) }
}

const SELECTION_REFUSED = /^(artifact_chat_disabled|selection_[a-z_]+)$/

const notReceived = () => `${currentBrand().full} didn’t get your question. Try again.`

const QUOTED_INLINE = '\n\nThe passage I mean, quoted from the page:\n'

function quotedInline<T extends { question: string; quote: string | null }>(blocks: T): T {
  const at = blocks.question.indexOf(QUOTED_INLINE)
  if (at < 0 || blocks.quote) return blocks
  const quote = blocks.question
    .slice(at + QUOTED_INLINE.length)
    .split('\n')
    .map((line) => line.replace(/^> ?/, ''))
    .join('\n')
  return { ...blocks, question: blocks.question.slice(0, at), quote }
}

function withQuote(question: string, quote: string): string {
  return `${question}${QUOTED_INLINE}${quote
    .split('\n')
    .map((line) => `> ${line}`)
    .join('\n')}`
}

const SERVER_WORDED = /^(companion|agent)_access$/

function failureOf(message: string, kind: string): Pick<AskAnswer, 'error' | 'retryable'> {
  const worded = SERVER_WORDED.test(kind) && message
  return {
    error: worded ? message : chatErrorCopy(currentBrand().full, message, kind),
    retryable: !worded && chatErrorRetryable(kind),
  }
}

export function useAskThread(
  api: ApiClient,
  { scope, start, resume, onDone, onTool, socket = browserSocket }: AskThreadOptions = {},
) {
  const [answer, setAnswer] = useState<AskAnswer | null>(null)
  const [history, setHistory] = useState<AskAnswer[]>([])
  const [chatId, setChatId] = useState<string | null>(null)
  const [resuming, setResuming] = useState(false)
  const latest = useRef<AskAnswer | null>(null)
  const opts = useRef({ start, resume, onDone, onTool, socket })
  opts.current = { start, resume, onDone, onTool, socket }
  const session = useRef<{ id: string; ws_url: string } | null>(null)
  const adopting = useRef<Promise<void> | null>(null)
  useEffect(() => {
    latest.current = answer
  }, [answer])
  const stream = useRef<ChatStream | null>(null)
  const turns = useRef(new Set<string>())
  const inFlight = useRef(false)
  const current = useRef<{
    frame: (frame: ServerFrame) => void
    fail: (error: unknown) => void
    patch: (next: Partial<AskAnswer>) => void
    text: () => string
    decide: (choice: ApprovalChoice) => void
    lost: () => boolean
  } | null>(null)
  const round = useRef(0)
  const last = useRef<{
    question: string
    context?: SendContext
    shown?: { question: string; quote: string }
  } | null>(null)
  const stopped = useRef(-1)
  const resumed = useRef<{ chatId: string; turnId: string | null } | null>(null)
  useEffect(
    () => () => {
      round.current += 1
      stream.current?.close()
    },
    [],
  )
  const epoch = useRef(0)
  const reset = () => {
    epoch.current += 1
    round.current += 1
    stream.current?.close()
    stream.current = null
    session.current = null
    adopting.current = null
    resumed.current = null
    turns.current = new Set()
    inFlight.current = false
    current.current = null
    setHistory((h) => (h.length > 0 ? [] : h))
    setAnswer(null)
    setChatId(null)
    setResuming(false)
  }
  useEffect(() => {
    reset()
    const find = opts.current.resume
    if (!scope || !find) return
    const mine = epoch.current
    const asked = round.current
    const client = chatApi(api)
    setResuming(true)
    adopting.current = (async () => {
      const id = await find(client).catch(() => null)
      if (!id || epoch.current !== mine) return
      const page = await client.messages(id, true).catch(() => null)
      if (epoch.current !== mine) return
      session.current = { id, ws_url: '' }
      setChatId(id)
      const messages = page?.messages ?? []
      for (const message of messages) if (message.turn_id) turns.current.add(message.turn_id)
      const earlier = answersFrom(id, messages)
      if (round.current !== asked) {
        setHistory((h) => [...earlier, ...h])
        return
      }
      const pending = messages.at(-1)
      const running =
        pending?.role === 'user'
          ? await client
              .status(id, pending.turn_id ? [pending.turn_id] : [])
              .then((s) => s.state === 'running' || s.state === 'possibly_running')
              .catch(() => false)
          : false
      if (epoch.current !== mine || round.current !== asked) return
      const settle = async (finishedTurn: boolean) => {
        const after = await client.messages(id, true).catch(() => null)
        if (epoch.current !== mine || round.current !== asked) return
        const rows = after?.messages ?? messages
        for (const message of rows) if (message.turn_id) turns.current.add(message.turn_id)
        const all = answersFrom(id, rows)
        const last = rows.at(-1)
        if (last?.role === 'user') {
          const blocks = userBlocks(typeof last.content === 'string' ? last.content : '')
          setHistory(all)
          setAnswer({
            ...finished(blocks.question, '', id, last.turn_id ?? null, blocks.quote),
            status: 'failed',
            error: finishedTurn
              ? `${currentBrand().full} didn’t answer this. Try again.`
              : `${currentBrand().full} is still working on this. Reload the page in a minute to see the answer.`,
            retryable: finishedTurn,
          })
          return
        }
        setHistory(all.slice(0, -1))
        setAnswer(all.at(-1) ?? null)
        if (finishedTurn) opts.current.onDone?.({ chatId: id, turnId: all.at(-1)?.turnId ?? null })
      }
      if (running && pending) {
        const blocks = userBlocks(typeof pending.content === 'string' ? pending.content : '')
        setHistory(earlier)
        setAnswer({
          ...finished(blocks.question, '', id, pending.turn_id ?? null, blocks.quote),
          status: 'working',
          note: 'Still working on this',
        })
        resumed.current = { chatId: id, turnId: pending.turn_id ?? null }
        void (async () => {
          for (let tries = 0; tries < 150; tries++) {
            await new Promise((done) => window.setTimeout(done, tries < 30 ? 2000 : 5000))
            if (epoch.current !== mine || round.current !== asked) return
            const now = await client.status(id, []).catch(() => null)
            if (!now || now.state === 'running' || now.state === 'possibly_running') continue
            resumed.current = null
            await settle(true)
            return
          }
          resumed.current = null
          await settle(false)
        })()
        return
      }
      if (pending?.role === 'user') {
        await settle(false)
        return
      }
      setHistory(earlier.slice(0, -1))
      setAnswer(earlier.at(-1) ?? null)
    })().finally(() => {
      if (epoch.current === mine) setResuming(false)
    })
  }, [scope, api])
  const run = async (
    question: string,
    context: SendContext | undefined,
    replace: boolean,
    shown?: { question: string; quote: string },
  ) => {
    last.current = { question, context, shown }
    const waiting = adopting.current
    round.current += 1
    const mine = round.current
    const patch = (next: Partial<AskAnswer>) => {
      if (round.current === mine)
        setAnswer((a) =>
          a && (a.status !== 'failed' || next.status === 'failed') ? { ...a, ...next } : a,
        )
    }
    const fail = (error: unknown) =>
      patch({
        status: 'failed',
        error: typeof error === 'string' ? error : humanError(error),
      })
    const before = latest.current
    if (
      !replace &&
      before &&
      (before.status === 'done' || before.status === 'failed') &&
      (before.text || before.status === 'failed')
    )
      setHistory((h) => [...h, before])
    const exact = context?.selection?.exact
    setAnswer({
      question: shown?.question ?? question,
      quote: shown?.quote ?? (typeof exact === 'string' && exact ? exact : null),
      text: '',
      status: 'starting',
      note: `Getting ${currentBrand().full} ready`,
      chatId: session.current?.id ?? null,
      turnId: null,
      error: null,
      approval: null,
    })
    if (waiting) await waiting.catch(() => undefined)
    if (round.current !== mine) return
    const client = chatApi(api)
    let chat = session.current
    if (!chat) {
      try {
        const created = await (opts.current.start ? opts.current.start(client) : client.create())
        chat = { id: created.id, ws_url: created.ws_url }
      } catch (error) {
        fail(error)
        return
      }
      if (round.current !== mine) return
      session.current = chat
      setChatId(chat.id)
      stream.current?.close()
      stream.current = null
      turns.current = new Set()
    }
    if (round.current !== mine) return
    const chatNow = chat.id
    patch({ chatId: chatNow })
    let text = ''
    let card: ApprovalCard | null = null
    const msgId = crypto.randomUUID()
    const earlier = new Set(turns.current)
    let own: string | null = null
    let acked = false
    let refusal = ''
    const onFrame = (frame: ServerFrame) => {
      if (round.current !== mine) return
      if (frame.type === 'user_message_ack') {
        if (frame.client_msg_id === msgId) {
          acked = true
          own = frame.turn_id ?? null
          if (own) patch({ turnId: own })
        }
        return
      }
      if (frame.type === 'user_message_nack') {
        if (frame.client_msg_id !== msgId) return
        if (typeof exact === 'string' && exact && SELECTION_REFUSED.test(frame.reason ?? '')) {
          void run(withQuote(question, exact), undefined, true, { question, quote: exact })
          return
        }
        patch({ status: 'failed', ...failureOf(frame.message || refusal, frame.reason ?? '') })
        return
      }
      const turn = 'turn_id' in frame && typeof frame.turn_id === 'string' ? frame.turn_id : null
      if (turn) {
        if (own ? turn !== own : !acked || earlier.has(turn)) return
        if (!own) patch({ turnId: turn })
        own = turn
      }
      if (stopped.current === mine && frame.type !== 'done' && frame.type !== 'error') return
      switch (frame.type) {
        case 'token':
          text += frame.text
          patch({ text, status: 'writing' })
          break
        case 'assistant_message':
          if (typeof frame.content === 'string' && frame.content) text = frame.content
          patch({ text, status: 'writing' })
          break
        case 'tool_call':
          patch({ status: text ? 'writing' : 'working', note: toolNote(frame.tool) })
          opts.current.onTool?.(frame.tool)
          break
        case 'approval_request':
          card = approvalCard(frame)
          patch({ approval: card, status: text ? 'writing' : 'working', note: 'Waiting for you' })
          break
        case 'approval_resolved':
          if (card && card.requestId === frame.request_id) {
            card = { ...card, decision: frame.decision, sending: false }
            patch({ approval: card, note: 'Thinking' })
          }
          break
        case 'done':
        case 'cancelled':
          patch({ text, status: 'done' })
          if (frame.type === 'done') opts.current.onDone?.({ chatId: chatNow, turnId: own })
          break
        case 'error':
          refusal = frame.message ?? ''
          patch({ status: 'failed', ...failureOf(refusal, frame.kind ?? '') })
          break
        default:
          break
      }
    }
    const decide = (choice: ApprovalChoice) => {
      if (!card || card.decision || card.sending) return
      const sent = stream.current?.sendFrame({
        type: 'approval_decision',
        request_id: card.requestId,
        decision: choice,
      })
      if (!sent) return
      card = { ...card, sending: true, submitted: choice }
      patch({ approval: card })
    }
    current.current = {
      frame: onFrame,
      fail,
      patch,
      text: () => text,
      decide,
      lost: () => !acked && stream.current?.isQueued(msgId) !== true,
    }
    let live = stream.current
    if (!live) {
      const now = () => current.current
      live = createChatStream({
        openSocket: opts.current.socket,
        mintTicket: (id) => client.ticket(id, [...turns.current]),
        cancelTurns: (id, ids) => client.cancel(id, ids),
        turnStatus: (id, ids) => client.status(id, ids),
        trackedTurnIds: () => [...turns.current],
        isTurnInFlight: () => inFlight.current,
        onFrame: (frame) => {
          if ('turn_id' in frame && typeof frame.turn_id === 'string')
            turns.current.add(frame.turn_id)
          now()?.frame(frame)
        },
        onFullRefresh: () => undefined,
        onStatus: (status) => {
          if (status.phase === 'failed')
            now()?.fail(status.message ?? `The connection to ${currentBrand().full} dropped.`)
          else if (status.phase === 'idle' && isBusy(latest.current) && now()?.lost() === true)
            now()?.fail(notReceived())
        },
        onUndelivered: () => now()?.fail(notReceived()),
        onAdmitting: () => now()?.patch({ status: 'working', note: 'Thinking' }),
        onSendFailure: (copy) => now()?.fail(copy),
        onStopCopy: () => undefined,
        onTicket: () => undefined,
        onRefused: (error) => now()?.fail(error),
        onTurn: (flight) => {
          inFlight.current = flight
          const c = now()
          if (flight && c) c.patch({ status: c.text() ? 'writing' : 'working', note: 'Thinking' })
        },
        onConnected: () => undefined,
        onReadOnly: (message) => now()?.fail(message),
      })
      stream.current = live
      await live.open(chat.id, chat.ws_url || undefined)
      if (round.current !== mine) return
    }
    const sent = await live.send(msgId, question, [], context ?? {})
    if (!sent) fail(notReceived())
  }
  const stop = () => {
    stopped.current = round.current
    const waiting = !stream.current ? resumed.current : null
    if (waiting?.turnId) {
      resumed.current = null
      round.current += 1
      void chatApi(api)
        .cancel(waiting.chatId, [waiting.turnId])
        .catch(() => undefined)
    }
    stream.current?.stop()
    setAnswer((a) => (a && a.status !== 'done' ? { ...a, status: 'done' } : a))
  }
  const ask = (question: string, context?: SendContext) => run(question, context, false)
  const retry = () => {
    if (last.current)
      void run(last.current.question, last.current.context, true, last.current.shown)
    else if (latest.current) void run(latest.current.question, undefined, true)
  }
  const decide = (choice: ApprovalChoice) => current.current?.decide(choice)
  const canRetry = last.current !== null || !answer?.quote
  return { answer, history, chatId, resuming, ask, stop, clear: reset, retry, decide, canRetry }
}

export type AskThread = ReturnType<typeof useAskThread>

export const isBusy = (answer: AskAnswer | null) =>
  answer?.status === 'starting' || answer?.status === 'working' || answer?.status === 'writing'
