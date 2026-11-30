import { bareName } from './artifactResult'
import type { ChatMessage, MessagePart, ToolPart, TranscriptItem } from './model'
import { messageText, segmentsOf } from './segments'
import { unwrapped } from './toolText'

export interface ExchangeAgent {
  id?: string
  name: string
}

export type ExchangeEntry =
  | { kind: 'in'; key: string; text: string }
  | { kind: 'out'; key: string; text: string; sending: boolean }
  | { kind: 'note'; key: string; text: string }

export interface Exchange {
  key: string
  agent: ExchangeAgent
  entries: ExchangeEntry[]
}

export type ExchangePiece =
  | { kind: 'answer'; message: ChatMessage; last: boolean; whole?: ChatMessage }
  | { kind: 'row'; row: Exchange }

export interface ExchangeStep {
  rows: Exchange[]
  hidden: boolean
  pieces?: ExchangePiece[]
}

const MESSAGE_TOOL = 'message_agent'
const QUOTED = '"(?:[^"\\\\]|\\\\.)*"'
const FRAME = new RegExp(
  `^Message from agent ${QUOTED}(?: \\(working for .*?\\))?\\. Reply with message_agent\\(to=${QUOTED}\\) when an answer is expected\\.`,
)
const RULES_LEAD = '\n\nThe person you work for wrote these Sharing Rules'
const TAGGED_RULES = /^[^\n]*\n<sharing_rules>\n[\s\S]*?\n<\/sharing_rules>/

export const agentMessageBody = (text: string): string => {
  const head = FRAME.exec(text)
  if (!head) return text
  let rest = text.slice(head[0].length)
  if (rest.startsWith(RULES_LEAD)) {
    const after = rest.slice(RULES_LEAD.length)
    const rules = TAGGED_RULES.exec(after)
    if (rules) rest = after.slice(rules[0].length)
  }
  return rest.replace(/^\n+/, '')
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const outcome = (part: ToolPart): Record<string, unknown> | null => {
  if (part.result === undefined) return null
  const out = unwrapped(part.result)
  return isRecord(out) ? out : null
}

const isMessageCall = (part: MessagePart): part is ToolPart => {
  if (part.type !== 'tool' || bareName(part.tool) !== MESSAGE_TOOL) return false
  if (part.state === 'output-error' || part.stopped) return false
  return part.state !== 'output-available' || outcome(part)?.status === 'sent'
}

const stringArg = (part: ToolPart, key: string): string => {
  const value = part.args[key]
  return typeof value === 'string' ? value.trim() : ''
}

const recipient = (part: ToolPart): ExchangeAgent => {
  const out = outcome(part)
  const id = typeof out?.agent_id === 'string' && out.agent_id ? out.agent_id : undefined
  const resolved = typeof out?.to === 'string' ? out.to.trim() : ''
  const name = resolved || stringArg(part, 'to') || 'another agent'
  return id ? { id, name } : { name }
}

const fold = (name: string) => name.normalize('NFKD').replace(/\p{M}/gu, '').trim().toLowerCase()

const sameAgent = (a: ExchangeAgent, b: ExchangeAgent) =>
  a.id && b.id ? a.id === b.id : fold(a.name) === fold(b.name)

type Chunk =
  | { kind: 'parts'; parts: MessagePart[] }
  | { kind: 'moved'; agent: ExchangeAgent; entries: ExchangeEntry[] }

const splitAssistant = (message: ChatMessage, foldNarration: boolean): Chunk[] => {
  const chunks: Chunk[] = []
  let said: { part: MessagePart; at: number }[] = []
  const keep = (...parts: MessagePart[]) => {
    const last = chunks.at(-1)
    if (last?.kind === 'parts') last.parts.push(...parts)
    else chunks.push({ kind: 'parts', parts })
  }
  const flush = () => {
    if (said.length > 0) keep(...said.map((item) => item.part))
    said = []
  }
  message.parts.forEach((part, at) => {
    if (part.type === 'text') {
      said.push({ part, at })
      return
    }
    if (!isMessageCall(part)) {
      flush()
      keep(part)
      return
    }
    const notes = foldNarration
      ? said.flatMap(({ part: line, at: index }): ExchangeEntry[] =>
          line.type === 'text' && line.text.trim()
            ? [{ kind: 'note', key: `${message.id}:${index}`, text: line.text.trim() }]
            : [],
        )
      : []
    if (foldNarration) said = []
    else flush()
    chunks.push({
      kind: 'moved',
      agent: recipient(part),
      entries: [
        ...notes,
        {
          kind: 'out',
          key: `${message.id}:${part.tool_use_id}`,
          text: stringArg(part, 'message'),
          sending: part.state === 'input-available',
        },
      ],
    })
  })
  flush()
  return chunks
}

const visible = (parts: readonly MessagePart[]) =>
  parts.some((part) => part.type !== 'text' || part.text.trim() !== '')

export const exchangeMessages = (exchange: Exchange) =>
  exchange.entries.filter((entry) => entry.kind !== 'note').length

export const exchangePlan = (items: readonly TranscriptItem[]): ExchangeStep[] => {
  const plan: ExchangeStep[] = items.map(() => ({ rows: [], hidden: false }))
  let open: Exchange | null = null
  let answeringAgent = false
  const add = (agent: ExchangeAgent, entries: ExchangeEntry[], key: string): Exchange | null => {
    if (open && sameAgent(open.agent, agent)) {
      if (!open.agent.id && agent.id) open.agent = { ...open.agent, id: agent.id }
      open.entries.push(...entries)
      return null
    }
    open = { key, agent: { ...agent }, entries: [...entries] }
    return open
  }
  items.forEach((item, index) => {
    const step = plan[index]
    if (!step) return
    if (item.kind !== 'message') {
      open = null
      return
    }
    const { message } = item
    if (message.role === 'user') {
      answeringAgent = message.senderAgent !== undefined
      if (!message.senderAgent) {
        open = null
        return
      }
      step.hidden = true
      const row = add(
        { id: message.senderAgent.id, name: message.senderAgent.name },
        [{ kind: 'in', key: message.id, text: agentMessageBody(messageText(message.parts)) }],
        `exchange-${message.id}`,
      )
      if (row) step.rows.push(row)
      return
    }
    const chunks = splitAssistant(message, answeringAgent)
    if (!chunks.some((chunk) => chunk.kind === 'moved')) {
      if (visible(message.parts)) open = null
      return
    }
    const pieces: ExchangePiece[] = []
    chunks.forEach((chunk, at) => {
      if (chunk.kind === 'moved') {
        const row = add(chunk.agent, chunk.entries, `exchange-${message.id}-${at}`)
        if (row) pieces.push({ kind: 'row', row })
        return
      }
      if (!visible(chunk.parts)) return
      open = null
      pieces.push({
        kind: 'answer',
        message: {
          ...message,
          id: `${message.id}~${at}`,
          parts: chunk.parts,
          streaming: false,
          files: undefined,
          agentQuestion: undefined,
        },
        last: false,
      })
    })
    const spoken = (piece: ExchangePiece) =>
      piece.kind === 'answer' &&
      segmentsOf(piece.message.parts).some((segment) => segment.kind !== 'steps')
    const lastAnswer = pieces.reduce(
      (last, piece, at) => (piece.kind === 'answer' && (spoken(piece) || last < 0) ? at : last),
      -1,
    )
    const final = pieces[lastAnswer]
    if (final?.kind === 'answer') {
      const trailing = pieces.slice(lastAnswer + 1)
      const kept = [
        ...final.message.parts,
        ...trailing.flatMap((piece) => (piece.kind === 'answer' ? piece.message.parts : [])),
      ]
      pieces.splice(
        lastAnswer,
        pieces.length - lastAnswer,
        {
          kind: 'answer',
          message: { ...message, parts: kept },
          whole: {
            ...message,
            parts: [
              ...pieces
                .slice(0, lastAnswer)
                .flatMap((piece) => (piece.kind === 'answer' ? piece.message.parts : [])),
              ...kept,
            ],
          },
          last: true,
        },
        ...trailing.filter((piece) => piece.kind === 'row'),
      )
    }
    step.pieces = pieces
  })
  return plan
}
