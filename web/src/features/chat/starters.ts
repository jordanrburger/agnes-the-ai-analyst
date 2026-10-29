import { DEFAULT_REACH_KEY, type AgentReachBlock, type Landing } from './landingApi'
import { resolveBlanks, type Span } from './placeholders'

export interface Starter {
  id: string
  label: string
  reason: string
  text: string
  blank: Span | null
}

export type StarterAction =
  | { kind: 'send'; text: string }
  | { kind: 'fill'; text: string; select: Span }

export const starterAction = (starter: Starter): StarterAction =>
  starter.blank
    ? { kind: 'fill', text: starter.text, select: starter.blank }
    : { kind: 'send', text: starter.text }

export interface StarterRow {
  starters: Starter[]
  note: string | null
}

export interface LandingAgent {
  slug: string | null | undefined
  mine: boolean | null | undefined
}

export interface LandingSource {
  own: AgentReachBlock | null
  source: AgentReachBlock | null
  shared: boolean
}

const zeroTasks = (brand: string, isAdmin: boolean): Starter[] =>
  (isAdmin
    ? [
        {
          id: 'zero-how-to-connect',
          label: 'How do I connect our data?',
          reason: `What ${brand} needs, and in what order`,
          text: 'How do I connect our data, and what happens after that before my team can ask anything?',
        },
        {
          id: 'zero-what-possible',
          label: 'What will people be able to ask?',
          reason: `What ${brand} can answer once data is connected`,
          text: 'Once our data is connected, what will my team be able to ask you — and what will you still not be able to answer?',
        },
      ]
    : [
        {
          id: 'zero-what-is-here',
          label: 'What is in this workspace?',
          reason: 'What exists here, and what you can reach',
          text: 'What is in this workspace, and what can I reach myself?',
        },
        {
          id: 'zero-get-access',
          label: 'How do I get access?',
          reason: 'Who grants it, and what to ask them for',
          text: 'How does access work here, and what exactly should I ask my admin for?',
        },
      ]
  ).map((task) => ({ ...task, blank: null }))

export const landingSource = (landing: Landing, agent: LandingAgent | null): LandingSource => {
  const shared = agent !== null && agent.mine === false
  const key = agent ? (agent.slug ?? '') : DEFAULT_REACH_KEY
  const own = shared ? null : (landing.chat_agent_reach[key] ?? null)
  const unscoped = agent !== null && !shared && !own?.scoped
  const source = unscoped ? (landing.chat_agent_reach[DEFAULT_REACH_KEY] ?? null) : own
  return { own, source, shared }
}

const provenance = (source: AgentReachBlock) =>
  !(source.scoped && source.reach.filter((item) => item.status === 'ready').length === 1)

export const starterRow = (
  landing: Landing,
  source: AgentReachBlock | null,
  brand: string,
): StarterRow => {
  const caps = landing.chat_capabilities
  if (caps.tables_total === 0) return { starters: zeroTasks(brand, caps.is_admin), note: null }
  const named = source !== null && provenance(source)
  const starters = (source?.starters ?? [])
    .filter((starter) => starter.text.trim())
    .map((starter, index): Starter => {
      const blanks = resolveBlanks(starter.text)
      const label = blanks?.text ?? starter.text
      const name = starter.source?.name ?? ''
      return {
        id: `agent-starter-${index}`,
        label,
        reason: named && name && !starter.text.includes(name) ? `from ${name}` : '',
        text: label,
        blank: blanks?.spans[0] ?? null,
      }
    })
  const note =
    !starters.length && source?.state === 'unauthored'
      ? 'No suggested questions for this data.'
      : null
  return { starters, note }
}
