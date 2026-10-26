export const ADD_COMMAND_MAX_WORDS = 8
export const ADD_COMMAND_MIN_SCORE = 60

export interface StackCandidate {
  id: string
  name?: string | null
  description?: string | null
  in_stack: boolean
  resource_type: string
}

export const addSubject = (text: string): { subject: string; query: string } | null => {
  const hit = /^(?:add|enable|install)\s+(.+)$/i.exec(text.trim())
  const captured = hit?.[1]
  if (!captured) return null
  const subject = captured.trim().replace(/[.!?]+$/, '')
  if (/[.!?;:]\s|\n/.test(subject)) return null
  const words = subject.split(/\s+/).filter(Boolean)
  if (words.length > ADD_COMMAND_MAX_WORDS) return null
  const query = subject
    .replace(/\b(the|a|an|package|data|memory|to|my|stack|please)\b/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  return { subject, query: query || subject }
}

export const matchScore = (needle: string, item: StackCandidate): number => {
  const hay = `${item.name ?? ''} ${item.id} ${item.description ?? ''}`.toLowerCase()
  const n = needle.toLowerCase().trim()
  if (!n) return 0
  if ((item.name ?? '').toLowerCase() === n) return 100
  if (n.length > 2 && hay.includes(n)) return 60
  const tokens = n.split(/\s+/).filter((t) => t.length > 2)
  const score = tokens.reduce((sum, t) => (hay.includes(t) ? sum + 12 : sum), 0)
  return Math.min(score, ADD_COMMAND_MIN_SCORE - 1)
}

export const confidentMatch = (
  query: string,
  items: readonly StackCandidate[],
): StackCandidate | null => {
  const ranked = items
    .filter((item) => !item.in_stack)
    .map((item) => ({ item, score: matchScore(query, item) }))
    .filter((entry) => entry.score > 0)
    .sort((a, b) => b.score - a.score)
  const [best, runnerUp] = ranked
  if (!best || best.score < ADD_COMMAND_MIN_SCORE) return null
  return runnerUp && runnerUp.score === best.score ? null : best.item
}

export const addedReply = (name: string) =>
  `Added **${name}** for your agents ✓ — it's live now, and listed under [Agents use it](/library?stack=in_stack).`

export const refusedReply = (name: string) =>
  `I couldn't add **${name}** — you may not have access. Ask your admin, or pick another from the [Catalog](/catalog).`

export interface AddCommandStack {
  browse: () => Promise<StackCandidate[]>
  subscribe: (resourceType: string, resourceId: string) => Promise<unknown>
  markStackSetup: () => Promise<void>
}

export const runAddCommand = async (
  stack: AddCommandStack,
  text: string,
): Promise<string | null> => {
  const parsed = addSubject(text)
  if (!parsed) return null
  const target = confidentMatch(parsed.query, await stack.browse().catch(() => []))
  if (!target) return null
  const name = target.name || target.id
  try {
    await stack.subscribe(target.resource_type, target.id)
  } catch {
    return refusedReply(name)
  }
  await stack.markStackSetup().catch(() => undefined)
  return addedReply(name)
}
