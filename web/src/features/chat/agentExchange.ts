import { bareName } from './artifactResult'
import type { ChatMessage, MessagePart, ToolPart, TranscriptItem } from './model'
import { messageText } from './segments'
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

export interface ExchangeStep {
  rows: Exchange[]
  hidden: boolean
  message?: ChatMessage
}

const MESSAGE_TOOL = 'message_agent'
const QUOTED = '"(?:[^"\\\\]|\\\\.)*"'
const FRAME = new RegExp(
  `^Message from agent ${QUOTED}(?: \\(working for .*?\\))?\\. Reply with message_agent\\(to=${QUOTED}\\) when an answer is expected\\.`,
)
const RULES_LEAD = '\n\nThe person you work for wrote these Sharing Rules'
const TAGGED_RULES = /^[^\n]*\n<sharing_rules>\n[\s\S]*?\n<\/sharing_rules>/
const UNTAGGED_RULES = /^[^\n]*(?:\n[^\n]+)*/

export const agentMessageBody = (text: string): string => {
  const head = FRAME.exec(text)
  if (!head) return text
  let rest = text.slice(head[0].length)
  if (rest.startsWith(RULES_LEAD)) {
    const after = rest.slice(RULES_LEAD.length)
    const rules = TAGGED_RULES.exec(after) ?? UNTAGGED_RULES.exec(after)
    rest = after.slice(rules?.[0].length ?? 0)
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

interface Moved {
  agent: ExchangeAgent
  entries: ExchangeEntry[]
}

const splitAssistant = (message: ChatMessage): { kept: MessagePart[]; moved: Moved[] } => {
  const kept: MessagePart[] = []
  const moved: Moved[] = []
  let said: { part: MessagePart; at: number }[] = []
  message.parts.forEach((part, at) => {
    if (part.type === 'text') {
      said.push({ part, at })
      return
    }
    if (isMessageCall(part)) {
      const notes = said.flatMap(({ part: line, at: index }): ExchangeEntry[] =>
        line.type === 'text' && line.text.trim()
          ? [{ kind: 'note', key: `${message.id}:${index}`, text: line.text.trim() }]
          : [],
      )
      said = []
      moved.push({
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
      return
    }
    kept.push(...said.map((item) => item.part), part)
    said = []
  })
  kept.push(...said.map((item) => item.part))
  return { kept, moved }
}

const visible = (parts: readonly MessagePart[]) =>
  parts.some((part) => part.type !== 'text' || part.text.trim() !== '')

export const exchangeMessages = (exchange: Exchange) =>
  exchange.entries.filter((entry) => entry.kind !== 'note').length

export const exchangePlan = (items: readonly TranscriptItem[]): ExchangeStep[] => {
  const plan: ExchangeStep[] = items.map(() => ({ rows: [], hidden: false }))
  let open: Exchange | null = null
  const add = (step: ExchangeStep, agent: ExchangeAgent, entries: ExchangeEntry[], key: string) => {
    if (open && sameAgent(open.agent, agent)) {
      if (!open.agent.id && agent.id) open.agent = { ...open.agent, id: agent.id }
      open.entries.push(...entries)
      return
    }
    open = { key, agent: { ...agent }, entries: [...entries] }
    step.rows.push(open)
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
      if (!message.senderAgent) {
        open = null
        return
      }
      step.hidden = true
      add(
        step,
        { id: message.senderAgent.id, name: message.senderAgent.name },
        [{ kind: 'in', key: message.id, text: agentMessageBody(messageText(message.parts)) }],
        `exchange-${message.id}`,
      )
      return
    }
    const { kept, moved } = splitAssistant(message)
    if (moved.length === 0) {
      if (visible(message.parts)) open = null
      return
    }
    step.message = { ...message, parts: kept }
    moved.forEach((group, at) =>
      add(step, group.agent, group.entries, `exchange-${message.id}-${at}`),
    )
    if (visible(kept)) open = null
  })
  return plan
}
