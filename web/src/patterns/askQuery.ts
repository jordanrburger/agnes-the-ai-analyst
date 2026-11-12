export interface AskVocabulary {
  kinds?: Record<string, string>
  people?: readonly { id: string; name: string }[]
  scopes?: Partial<Record<AskScope, string>>
  sinceBuckets?: readonly number[]
  labels?: { kind?: string; person?: string; since?: string; text?: string }
}

export type AskScope = 'mine' | 'shared' | 'watching' | 'archived' | 'pinned'

export interface AskIntent {
  explicitKind?: boolean
  kinds: string[]
  people: string[]
  scope: AskScope | null
  sinceDays: number | null
  text: string
}

const STOP = new Set([
  'a',
  'an',
  'the',
  'all',
  'any',
  'my',
  'me',
  'i',
  'show',
  'find',
  'list',
  'get',
  'give',
  'please',
  'with',
  'that',
  'which',
  'what',
  'from',
  'by',
  'about',
  'on',
  'of',
  'in',
  'for',
  'to',
  'and',
  'are',
  'is',
  'were',
  'was',
  'have',
  'has',
  'some',
  'made',
  'created',
  'wrote',
  'written',
  'built',
  'edited',
  'updated',
  'shared',
  'sent',
  'added',
  'uploaded',
  'saved',
])

const SCOPE_PHRASES: [RegExp, AskScope][] = [
  [/\b(shared with me|sent to me|others shared|shared to me)\b/, 'shared'],
  [/\b(i made|i created|i wrote|i own|my own|mine|made by me|created by me)\b/, 'mine'],
  [/\b(i watch|i follow|watching|followed)\b/, 'watching'],
  [/\b(archived)\b/, 'archived'],
  [/\b(pinned)\b/, 'pinned'],
]

const TIME_PHRASES: [RegExp, number][] = [
  [/\b(today)\b/, 1],
  [/\b(yesterday)\b/, 2],
  [/\b(this week|past week|last week|last 7 days)\b/, 7],
  [/\b(last two weeks|past two weeks|last 14 days)\b/, 14],
  [/\b(this month|past month|last month|last 30 days)\b/, 30],
  [/\b(this quarter|last quarter|last 90 days|past 3 months|last 3 months)\b/, 90],
  [/\b(this year|last year|past year)\b/, 365],
]

const B = '(?<![\\p{L}\\p{N}])'
const E = '(?![\\p{L}\\p{N}])'
const word = (body: string) => new RegExp(`${B}(?:${body})${E}`, 'u')

const plural = (word: string) =>
  word.endsWith('y') ? `${word.slice(0, -1)}ies` : word.endsWith('s') ? word : `${word}s`

export function looksLikeAsk(text: string): boolean {
  const words = text.trim().split(/\s+/).filter(Boolean)
  return words.length >= 3
}

export function parseAsk(input: string, vocabulary: AskVocabulary = {}): AskIntent {
  const original = ` ${input.replace(/[?.!,]/g, ' ').replace(/\s+/g, ' ')} `
  let rest = original.toLowerCase()
  const take = (pattern: RegExp) => {
    const hit = pattern.test(rest)
    if (hit) rest = rest.replace(pattern, ' ')
    return hit
  }
  let scope: AskScope | null = null
  for (const [pattern, value] of SCOPE_PHRASES) {
    if (vocabulary.scopes?.[value] === undefined) continue
    if (take(pattern)) {
      scope = value
      break
    }
  }
  let sinceDays: number | null = null
  for (const [pattern, days] of TIME_PHRASES) {
    if (take(pattern)) {
      sinceDays = days
      break
    }
  }
  if (sinceDays !== null && vocabulary.sinceBuckets) {
    const found = sinceDays
    sinceDays = [...vocabulary.sinceBuckets].sort((a, b) => a - b).find((b) => b >= found) ?? null
  }
  const kinds: string[] = []
  let explicitKind = false
  const kindWords = Object.entries(vocabulary.kinds ?? {}).sort((a, b) => b[0].length - a[0].length)
  for (const [term, value] of kindWords) {
    const many = plural(term)
    if (many !== term && word(escape(many)).test(rest)) explicitKind = true
    if (take(word(`${escape(term)}|${escape(many)}`)) && !kinds.includes(value)) kinds.push(value)
  }
  const people: string[] = []
  for (const person of vocabulary.people ?? []) {
    const firstName = person.name.split(/\s+/)[0] ?? ''
    const full = person.name.toLowerCase()
    const lower = escape(firstName.toLowerCase())
    const capitalised =
      word(`${escape(firstName)}(?:'s)?`).test(original) ||
      word(`(?:from|by|with|of|for)\\s+${lower}(?:'s)?`).test(rest) ||
      word(`${lower}'s`).test(rest)
    if (full && take(word(`${escape(full)}(?:'s)?`))) people.push(person.id)
    else if (
      firstName.length > 2 &&
      capitalised &&
      take(word(`${escape(firstName.toLowerCase())}(?:'s)?`))
    )
      people.push(person.id)
  }
  const text = rest
    .split(' ')
    .filter((word) => word && !STOP.has(word))
    .join(' ')
    .trim()
  return { kinds, people, scope, sinceDays, text, explicitKind }
}

export function understood(intent: AskIntent): boolean {
  return (
    (intent.kinds.length > 0 && intent.explicitKind !== false) ||
    intent.people.length > 0 ||
    intent.scope !== null ||
    intent.sinceDays !== null
  )
}

function escape(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}
