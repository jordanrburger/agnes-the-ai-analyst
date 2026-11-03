import type { StatusTone } from '../../patterns'
import type { DefinitionRow } from './definitions'
import type { KnowledgeDecisionRow } from './decisionGroups'
import type { KnowledgeMemoryRow } from './memoryGroups'

export type TopicState = 'conflict' | 'waiting' | 'agreed' | 'not_reviewed'

export interface TopicSide {
  kind: 'decision' | 'memory' | 'definition'
  id: string
  title: string
  statement: string
  label: string
  mark: { tone: StatusTone; label: string } | null
}

export interface Disagreement {
  key: string
  a: TopicSide
  b: TopicSide
  why: 'conflict' | 'settled'
  canSettle: boolean
}

export interface AgentsUse {
  text: string
  from: string
  kind: 'decision' | 'definition'
}

export interface Topic {
  id: string
  name: string
  aliases: string[]
  area: string | null
  state: TopicState
  definitions: DefinitionRow[]
  answers: DefinitionRow[]
  decisions: KnowledgeDecisionRow[]
  memory: KnowledgeMemoryRow[]
  disagreements: Disagreement[]
  agentsUse: AgentsUse | null
  needsYou: boolean
  size: number
  duplicates: string[]
  related: string[]
  family: boolean
}

export interface TopicArea {
  name: string
  slug: string
  description?: string | null
}

export interface TopicInput {
  definitions: readonly DefinitionRow[]
  decisions: readonly KnowledgeDecisionRow[]
  memory: readonly KnowledgeMemoryRow[]
  areas?: readonly TopicArea[]
}

const MEASURE_WORDS = new Set([
  'monthly',
  'weekly',
  'daily',
  'annual',
  'annualized',
  'annualised',
  'quarterly',
  'yearly',
  'rate',
  'ratio',
  'count',
  'number',
  'total',
  'average',
  'avg',
  'mean',
  'median',
  'percent',
  'share',
])

const GENERIC_WORDS = new Set([
  ...MEASURE_WORDS,
  'revenue',
  'value',
  'customer',
  'account',
  'deal',
  'of',
  'and',
  'the',
  '&',
])

export const ORG_WIDE = 'Organization-wide'

const FAMILY_MIN = 3

export function areaFor(
  category: string | null | undefined,
  areas: readonly TopicArea[],
): string | null {
  if (!category) return null
  const parts = category
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)
  const whole = parts.join('-')
  const exact = areas.find((a) => a.slug === whole || a.name.toLowerCase() === parts.join(' '))
  if (exact) return exact.name
  const head = parts[0]!
  const byHead = areas.find((a) => a.slug === head || a.name.toLowerCase() === head)
  if (byHead) return byHead.name
  return null
}

const LEAD_SKIP = new Set(['we', 'our', 'the', 'a', 'an', 'all', 'every', 'any'])
const TAIL_SKIP = new Set([
  'a',
  'an',
  'the',
  'is',
  'are',
  'means',
  'mean',
  'starts',
  'start',
  'follows',
  'follow',
  'excludes',
  'includes',
  'need',
  'needs',
  'uses',
  'use',
  'in',
  'on',
  'of',
  'for',
  'per',
  'trip',
])

const ACRONYM = /^[A-Z0-9&]{2,5}$/

const singular = (word: string) =>
  word.length > 3 && word.endsWith('s') && !word.endsWith('ss') ? word.slice(0, -1) : word

export function words(text: string): string[] {
  return text
    .replace(/[_-]+/g, ' ')
    .replace(/[^\p{L}\p{N}&\s]+/gu, ' ')
    .split(/\s+/)
    .filter(Boolean)
}

const norm = (text: string) => words(text).map((w) => singular(w.toLowerCase()))

export function slugOf(name: string): string {
  return (
    words(name.replace(/&/g, ' and ').replace(/%/g, ' percent '))
      .map((w) => w.toLowerCase())
      .join('-') || 'topic'
  )
}

function namesOf(row: DefinitionRow): string[] {
  const raw = [row.name, row.glossary?.name ?? '', ...row.aliases, ...row.synonyms]
  const out: string[] = []
  for (const name of raw) {
    if (!name.trim()) continue
    const inner = /^(.*?)\s*\((.+)\)\s*$/.exec(name)
    if (inner) out.push(inner[1]!, inner[2]!)
    else out.push(name)
  }
  return [...new Set(out.map((n) => n.trim()).filter(Boolean))]
}

interface Matcher {
  topic: number
  original: string
  tokens: string[]
  acronym: boolean
  area?: string | null
}

function findSpan(title: string, m: Matcher): [number, number] | null {
  const raw = words(title)
  const tokens = raw.map((w) => singular(w.toLowerCase()))
  for (let i = 0; i + m.tokens.length <= tokens.length; i++) {
    let hit = true
    for (let j = 0; j < m.tokens.length; j++) {
      if (tokens[i + j] !== m.tokens[j]) {
        hit = false
        break
      }
    }
    if (!hit) continue
    if (m.acronym && raw[i] !== m.original) continue
    return [i, i + m.tokens.length]
  }
  return null
}

function matchTopics(title: string, matchers: readonly Matcher[], area?: string | null): number[] {
  const spans: { topic: number; span: [number, number] }[] = []
  for (const m of matchers) {
    if (m.area !== undefined && m.area !== area) continue
    const span = findSpan(title, m)
    if (span) spans.push({ topic: m.topic, span })
  }
  const kept = spans.filter(
    (s) =>
      !spans.some(
        (o) =>
          o !== s &&
          o.topic !== s.topic &&
          o.span[0] <= s.span[0] &&
          o.span[1] >= s.span[1] &&
          o.span[1] - o.span[0] > s.span[1] - s.span[0],
      ),
  )
  return [...new Set(kept.map((s) => s.topic))]
}

function leadKey(title: string): string | null {
  const tokens = norm(title).filter((w, i, all) => !(i === 0 && LEAD_SKIP.has(w)) || all.length < 2)
  const head = tokens.filter((w) => !LEAD_SKIP.has(w)).slice(0, 2)
  return head.length === 2 ? head.join(' ') : null
}

const VERBS = new Set([
  'is',
  'are',
  'means',
  'mean',
  'starts',
  'start',
  'follows',
  'follow',
  'excludes',
  'includes',
  'need',
  'needs',
  'uses',
  'use',
  'come',
  'comes',
  'caused',
  'finishes',
  'launched',
  'live',
  'lives',
  'rotate',
  'rotates',
])

const bare = (token: string) => singular(token.toLowerCase().replace(/[^\p{L}\p{N}&%]+/gu, ''))

function commonName(titles: readonly string[]): string {
  const split = titles.map((t) => t.split(/\s+/).filter(Boolean))
  const first = split[0] ?? []
  let n = 0
  while (
    n < first.length &&
    split.every((w) => w[n] !== undefined && bare(w[n]!) === bare(first[n]!))
  )
    n++
  let name = first.slice(0, n)
  const verb = name.findIndex((w, i) => i > 0 && VERBS.has(bare(w)))
  if (verb > 0) name = name.slice(0, verb)
  while (name.length > 1 && TAIL_SKIP.has(bare(name[name.length - 1]!))) name = name.slice(0, -1)
  if (name.length === 0) name = first.slice(0, 3)
  const text = name.join(' ').replace(/[,;:.]+$/, '')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

class Groups {
  private parent = new Map<string, string>()
  find(x: string): string {
    const p = this.parent.get(x) ?? x
    if (p === x) return x
    const root = this.find(p)
    this.parent.set(x, root)
    return root
  }
  union(a: string, b: string) {
    const ra = this.find(a)
    const rb = this.find(b)
    if (ra !== rb) this.parent.set(rb, ra)
  }
}

const decisionSide = (row: KnowledgeDecisionRow): TopicSide => ({
  kind: 'decision',
  id: row.decision?.id ?? row.key,
  title: row.title,
  statement: row.decision?.statement ?? row.summary,
  label: 'Decision',
  mark: row.mark ? { tone: row.mark.tone, label: row.mark.label } : null,
})

const memorySide = (row: KnowledgeMemoryRow): TopicSide => ({
  kind: 'memory',
  id: row.item.id,
  title: row.title,
  statement: row.statement,
  label: 'Learned',
  mark: row.mark,
})

function majority(values: readonly (string | null)[]): string | null {
  const counts = new Map<string, number>()
  for (const v of values) if (v) counts.set(v, (counts.get(v) ?? 0) + 1)
  let best: string | null = null
  let most = 0
  for (const [v, c] of counts)
    if (c > most) {
      best = v
      most = c
    }
  return best
}

const ORDER: Record<TopicState, number> = { conflict: 0, waiting: 1, agreed: 2, not_reviewed: 3 }

export function buildTopics(input: TopicInput): Topic[] {
  const anchors = input.definitions.filter((d) => d.kind !== 'query')
  const answers = input.definitions.filter((d) => d.kind === 'query')
  const merged: { rows: DefinitionRow[]; names: string[]; title?: string; area?: string | null }[] =
    []
  const byToken = new Map<string, number>()
  for (const row of anchors) {
    const names = namesOf(row)
    const keys = names.map((n) => norm(n).join(' '))
    const hit = keys.map((k) => byToken.get(k)).find((i) => i !== undefined)
    const at = hit ?? merged.push({ rows: [], names: [] }) - 1
    merged[at]!.rows.push(row)
    merged[at]!.names.push(...names)
    for (const k of keys) if (!byToken.has(k)) byToken.set(k, at)
  }

  for (let i = merged.length - 1; i >= 0; i--) {
    const group = merged[i]!
    if (group.rows.some((r) => r.kind === 'term')) continue
    const own = norm(group.rows[0]!.name)
    const into = merged.findIndex((other, j) => {
      if (j === i || !other.rows.some((r) => r.kind === 'term')) return false
      return other.rows
        .filter((r) => r.kind === 'term')
        .some((term) => {
          const t = norm(term.name)
          const rest = own.filter((w) => !t.includes(w))
          return (
            t.every((w) => own.includes(w)) &&
            rest.length > 0 &&
            rest.every((w) => MEASURE_WORDS.has(w))
          )
        })
    })
    if (into < 0) continue
    merged[into]!.rows.push(...group.rows)
    merged[into]!.names.push(...group.names)
    merged.splice(i, 1)
  }

  const familyWords = (group: (typeof merged)[number]) =>
    new Set(
      group.rows.flatMap((r) =>
        norm(r.name.replace(/\(.*\)/, '')).filter((w) => w.length > 3 && !GENERIC_WORDS.has(w)),
      ),
    )
  const holders = new Map<string, number[]>()
  merged.forEach((group, i) => {
    for (const w of familyWords(group)) holders.set(w, [...(holders.get(w) ?? []), i])
  })
  const families = [...holders.entries()]
    .filter(([, at]) => at.length >= FAMILY_MIN)
    .sort((a, b) => b[1].length - a[1].length)
  const taken = new Set<number>()
  const drop = new Set<number>()
  for (const [word, at] of families) {
    const free = at.filter((i) => !taken.has(i))
    if (free.length < FAMILY_MIN) continue
    const [into, ...rest] = free
    const target = merged[into!]!
    for (const i of rest) {
      target.rows.push(...merged[i]!.rows)
      target.names.push(...merged[i]!.names)
      drop.add(i)
    }
    target.title = word.charAt(0).toUpperCase() + word.slice(1)
    target.area =
      target.rows.map((r) => areaFor(r.category, input.areas ?? [])).find(Boolean) ?? null
    for (const i of free) taken.add(i)
  }
  for (const i of [...drop].sort((a, b) => b - a)) merged.splice(i, 1)

  const matchers: Matcher[] = merged.flatMap((m, topic) => [
    ...[...new Set(m.names)].map((original) => ({
      topic,
      original,
      tokens: norm(original),
      acronym: ACRONYM.test(original),
    })),
    ...(m.title
      ? [{ topic, original: m.title, tokens: norm(m.title), acronym: false, area: m.area ?? null }]
      : []),
  ])

  const decisions = input.decisions.filter((d) => d.kind === 'decision' && d.decision)
  const memory = input.memory.filter((m) => m.item.state !== 'retired' && !m.item.dismissed)
  type Item = { id: string; title: string; area: string | null }
  const items: Item[] = [
    ...decisions.map((d) => ({ id: `d:${d.decision!.id}`, title: d.title, area: d.area })),
    ...memory.map((m) => ({ id: `m:${m.item.id}`, title: m.title, area: m.area })),
  ]
  const memIds = new Set(memory.map((m) => m.item.id))
  const decIds = new Set(decisions.map((d) => d.decision!.id))
  const groups = new Groups()
  for (const d of decisions)
    for (const s of d.decision!.settles ?? [])
      if (memIds.has(s.id)) groups.union(`d:${d.decision!.id}`, `m:${s.id}`)
  for (const m of memory) {
    for (const c of m.item.conflicts_with ?? [])
      if (c.kind === 'item' && memIds.has(c.id)) groups.union(`m:${m.item.id}`, `m:${c.id}`)
    const by = m.item.settled_by?.decision_id
    if (by && decIds.has(by)) groups.union(`d:${by}`, `m:${m.item.id}`)
  }

  const direct = new Map<string, number[]>()
  for (const it of items) direct.set(it.id, matchTopics(it.title, matchers, it.area))
  const unmatched = items.filter((it) => (direct.get(it.id) ?? []).length === 0)
  const leads = new Map<string, string>()
  for (const it of unmatched) {
    const key = leadKey(it.title)
    if (!key) continue
    const seen = leads.get(key)
    if (seen) groups.union(seen, it.id)
    else leads.set(key, it.id)
  }

  const clusterTopics = new Map<string, number[]>()
  for (const it of items) {
    const root = groups.find(it.id)
    const own = direct.get(it.id) ?? []
    clusterTopics.set(root, [...new Set([...(clusterTopics.get(root) ?? []), ...own])])
  }

  const extra: { names: string[]; titles: string[] }[] = []
  const extraOf = new Map<string, number>()
  const clusters = new Map<string, Item[]>()
  for (const it of items) {
    const root = groups.find(it.id)
    clusters.set(root, [...(clusters.get(root) ?? []), it])
  }
  for (const [root, members] of clusters) {
    if ((clusterTopics.get(root) ?? []).length > 0) continue
    if (members.length < 2 && !members.some((m) => m.id.startsWith('d:'))) continue
    const name = commonName(members.map((m) => m.title))
    const lead = norm(name).join(' ')
    const anchor = merged.findIndex((m) => m.names.some((n) => norm(n).join(' ').startsWith(lead)))
    if (anchor >= 0 && lead.split(' ').length >= 2) {
      clusterTopics.set(root, [anchor])
      continue
    }
    extraOf.set(root, merged.length + extra.length)
    extra.push({ names: [name], titles: members.map((m) => m.title) })
  }

  const topicCount = merged.length + extra.length
  const decOf: KnowledgeDecisionRow[][] = Array.from({ length: topicCount }, () => [])
  const memOf: KnowledgeMemoryRow[][] = Array.from({ length: topicCount }, () => [])
  const targets = (id: string): number[] => {
    const root = groups.find(id)
    const fromCluster = clusterTopics.get(root) ?? []
    if (fromCluster.length > 0) return fromCluster
    const x = extraOf.get(root)
    return x === undefined ? [] : [x]
  }
  for (const d of decisions) for (const t of targets(`d:${d.decision!.id}`)) decOf[t]!.push(d)
  for (const m of memory) for (const t of targets(`m:${m.item.id}`)) memOf[t]!.push(m)

  const answerOf: DefinitionRow[][] = Array.from({ length: topicCount }, () => [])
  for (const a of answers) for (const t of matchTopics(a.name, matchers)) answerOf[t]!.push(a)

  const memById = new Map(memory.map((m) => [m.item.id, m]))
  const decById = new Map(decisions.map((d) => [d.decision!.id, d]))

  const topics: Topic[] = []
  for (let t = 0; t < topicCount; t++) {
    const anchor = t < merged.length ? merged[t]! : null
    const defs = anchor?.rows ?? []
    const decs = decOf[t]!
    const mems = memOf[t]!
    const size = defs.length + decs.length + mems.length + answerOf[t]!.length
    if (!anchor && size < 2 && decs.length === 0) continue
    const primary = defs.find((d) => d.kind === 'metric') ?? defs[0]
    const termName = defs.find((d) => d.kind === 'term')?.name ?? primary?.glossary?.name
    const name = anchor?.title ?? termName ?? primary?.name ?? extra[t - merged.length]!.names[0]!
    const aliasSeen = new Set([name.toLowerCase()])
    const family = Boolean(anchor?.title)
    const aliases: string[] = []
    for (const raw of family ? [] : (anchor?.names ?? [])) {
      if (raw.includes('/')) continue
      const alias = raw.replace(/_/g, ' ').trim()
      const key = alias.toLowerCase()
      if (!alias || aliasSeen.has(key)) continue
      aliasSeen.add(key)
      aliases.push(alias)
    }

    const disagreements: Disagreement[] = []
    const seen = new Set<string>()
    for (const m of mems) {
      for (const c of m.item.conflicts_with ?? []) {
        const other = c.kind === 'item' ? memById.get(c.id) : undefined
        if (!other) continue
        const key = [m.item.id, other.item.id].sort().join('|')
        if (seen.has(key)) continue
        seen.add(key)
        disagreements.push({
          key,
          a: memorySide(m),
          b: memorySide(other),
          why: 'conflict',
          canSettle: m.item.can_retire === true && other.item.can_retire === true,
        })
      }
      const by = m.item.settled_by
      const dec = by ? decById.get(by.decision_id) : undefined
      if (dec && m.item.state === 'active') {
        const key = `${dec.decision!.id}|${m.item.id}`
        if (!seen.has(key)) {
          seen.add(key)
          disagreements.push({
            key,
            a: decisionSide(dec),
            b: memorySide(m),
            why: 'settled',
            canSettle: m.item.can_retire === true,
          })
        }
      }
    }

    const agreedDecision = decs.find((d) => d.decision?.binding)
    const agreedDefinition = defs.find((d) => d.review === 'agreed')
    const agentsUse: AgentsUse | null = family
      ? null
      : agreedDecision
        ? {
            text: agreedDecision.decision!.statement || agreedDecision.title,
            from: `the decision “${agreedDecision.title}”`,
            kind: 'decision',
          }
        : agreedDefinition
          ? {
              text: agreedDefinition.glossary?.text || agreedDefinition.summary,
              from: `the agreed ${agreedDefinition.kind === 'metric' ? 'metric' : 'term'} “${agreedDefinition.name}”`,
              kind: 'definition',
            }
          : null

    const state: TopicState =
      disagreements.some((d) => d.why === 'conflict') || mems.some((m) => m.item.disputed)
        ? 'conflict'
        : decs.some((d) => !d.decision?.binding)
          ? 'waiting'
          : agentsUse
            ? 'agreed'
            : 'not_reviewed'

    topics.push({
      id: slugOf(name),
      name,
      aliases,
      area:
        majority(decs.map((d) => d.area)) ??
        defs.map((d) => areaFor(d.category, input.areas ?? [])).find(Boolean) ??
        majority(mems.map((m) => m.area)) ??
        (decs.length > 0 ? ORG_WIDE : null),
      state,
      definitions: defs,
      answers: answerOf[t]!,
      decisions: decs,
      memory: mems,
      disagreements,
      agentsUse,
      needsYou: decs.some((d) => d.needsAction) || mems.some((m) => m.needsAction),
      related: [],
      family: Boolean(anchor?.title),
      duplicates: mems
        .filter((m) =>
          decs.some((d) => d.title.trim().toLowerCase() === m.title.trim().toLowerCase()),
        )
        .map((m) => m.item.id),
      size,
    })
  }
  const topicOfDef = new Map<string, Topic>()
  for (const topic of topics)
    for (const d of topic.definitions) {
      topicOfDef.set(d.id, topic)
      if (d.glossary) topicOfDef.set(d.glossary.id, topic)
    }
  const significant = (t: Topic) =>
    new Set(norm(t.name.replace(/\(.*\)/, '')).filter((w) => w.length > 3 && !GENERIC_WORDS.has(w)))
  const sig = new Map(topics.map((t) => [t, significant(t)]))
  for (const topic of topics) {
    const found: Topic[] = []
    for (const d of topic.definitions)
      for (const ref of d.seeAlso) {
        const other = topicOfDef.get(ref)
        if (other && other !== topic && !found.includes(other)) found.push(other)
      }
    const mine = sig.get(topic)!
    for (const other of topics) {
      if (other === topic || found.includes(other)) continue
      if ([...sig.get(other)!].some((w) => mine.has(w))) found.push(other)
    }
    topic.related = found.slice(0, 6).map((t) => t.name)
  }
  const used = new Map<string, number>()
  for (const topic of topics) {
    const n = used.get(topic.id) ?? 0
    used.set(topic.id, n + 1)
    if (n > 0) topic.id = `${topic.id}-${n + 1}`
  }
  const byName = new Map(topics.map((t) => [t.name, t]))
  for (const topic of topics)
    for (const name of topic.related) {
      const other = byName.get(name)
      if (other && !other.related.includes(topic.name)) other.related.push(topic.name)
    }
  const idOf = new Map(topics.map((t) => [t.name, t.id]))
  for (const topic of topics)
    topic.related = topic.related.slice(0, 8).map((name) => idOf.get(name) ?? name)
  return topics.sort(
    (a, b) => ORDER[a.state] - ORDER[b.state] || b.size - a.size || a.name.localeCompare(b.name),
  )
}

export const topicHref = (id: string) => `/knowledge/topics/${encodeURIComponent(id)}`

export function familyLine(t: Pick<Topic, 'definitions'>): string {
  const names = t.definitions.map((d) => d.name)
  const list =
    names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0]
  return `${names.length} related measures: ${list}.`
}
