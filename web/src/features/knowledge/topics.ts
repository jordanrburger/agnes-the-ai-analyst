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

export interface UseSource {
  sel: string
  name: string
}

export interface AgentsUse {
  text: string
  from: string
  kind: 'decision' | 'definition'
  rules: { text: string; from: string; source: UseSource }[]
  agreed: boolean
  by: string | null
  on: string | null
  source: UseSource
}

export interface TopicShape {
  id: string
  name: string
  area: string | null
  family: boolean
  related: string[]
  definitions: string[]
  answers: string[]
  decisions: string[]
  memory: string[]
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

export interface TopicRows {
  definitions: readonly DefinitionRow[]
  decisions: readonly KnowledgeDecisionRow[]
  memory: readonly KnowledgeMemoryRow[]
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
  label: 'Company memory',
  mark: row.mark,
})

const ORDER: Record<TopicState, number> = { conflict: 0, waiting: 1, agreed: 2, not_reviewed: 3 }

function aliasesOf(name: string, defs: readonly DefinitionRow[]): string[] {
  const seen = new Set([name.toLowerCase()])
  const out: string[] = []
  for (const d of defs)
    for (const raw of [d.name, d.glossary?.name ?? '', ...d.synonyms]) {
      if (!raw || raw.includes('/')) continue
      const inner = /^(.*?)\s*\((.+)\)\s*$/.exec(raw)
      for (const part of inner ? [inner[1]!, inner[2]!] : [raw]) {
        const alias = part.replace(/_/g, ' ').trim()
        const key = alias.toLowerCase()
        if (!alias || seen.has(key)) continue
        seen.add(key)
        out.push(alias)
      }
    }
  return out
}

function disagreementsOf(
  decs: readonly KnowledgeDecisionRow[],
  mems: readonly KnowledgeMemoryRow[],
): Disagreement[] {
  const memById = new Map(mems.map((m) => [m.item.id, m]))
  const decById = new Map(decs.map((d) => [d.decision!.id, d]))
  const out: Disagreement[] = []
  const seen = new Set<string>()
  for (const m of mems) {
    for (const c of m.item.conflicts_with ?? []) {
      const other = c.kind === 'item' ? memById.get(c.id) : undefined
      if (!other) continue
      const key = [m.item.id, other.item.id].sort().join('|')
      if (seen.has(key)) continue
      seen.add(key)
      out.push({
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
      if (seen.has(key)) continue
      seen.add(key)
      out.push({
        key,
        a: decisionSide(dec),
        b: memorySide(m),
        why: 'settled',
        canSettle: m.item.can_retire === true,
      })
    }
  }
  return out
}

function agentsUseOf(
  family: boolean,
  decs: readonly KnowledgeDecisionRow[],
  defs: readonly DefinitionRow[],
): AgentsUse | null {
  if (family) return null
  const agreed = decs.filter((d) => d.decision?.binding)
  const definition = defs.find((d) => d.review === 'agreed')
  const decisionSource = (d: KnowledgeDecisionRow): UseSource => ({
    sel: `decision:${d.decision!.id}`,
    name: d.title,
  })
  const definitionSource = (d: DefinitionRow): UseSource => ({
    sel: `definition:${d.key}`,
    name: d.name,
  })
  const rule = (d: KnowledgeDecisionRow) => ({
    text: d.decision!.statement || d.title,
    from: `the decision “${d.title}”`,
    source: decisionSource(d),
  })
  const defUse = (d: DefinitionRow, isAgreed: boolean): AgentsUse => ({
    text: d.glossary?.text || d.summary,
    from: `the ${isAgreed ? 'agreed ' : ''}${d.kind === 'metric' ? 'metric' : 'term'} “${d.name}”`,
    kind: 'definition',
    rules: agreed.map(rule),
    agreed: isAgreed,
    by: isAgreed ? d.approver : null,
    on: isAgreed ? d.approvedAt : null,
    source: definitionSource(d),
  })
  if (definition) return defUse(definition, true)
  const [first, ...rest] = agreed
  if (first)
    return {
      ...rule(first),
      kind: 'decision',
      rules: rest.map(rule),
      agreed: true,
      by: first.decision!.decided_by_name || null,
      on: first.decision!.confirmed_at ?? first.decision!.decided_at,
    }
  const worded = defs.filter((d) => d.kind !== 'query' && (d.glossary?.text || d.summary))
  const fallback = worded.find((d) => d.kind === 'term') ?? worded[0]
  return fallback ? defUse(fallback, false) : null
}

export function assembleTopics(shapes: readonly TopicShape[], rows: TopicRows): Topic[] {
  const defByKey = new Map<string, DefinitionRow>()
  for (const d of rows.definitions) {
    defByKey.set(d.key, d)
    if (d.glossary) defByKey.set(`def:term:${d.glossary.id}`, d)
  }
  const decById = new Map(
    rows.decisions.filter((d) => d.decision).map((d) => [d.decision!.id, d] as const),
  )
  const memById = new Map(rows.memory.map((m) => [m.item.id, m]))
  const pick = <T>(ids: readonly string[], from: Map<string, T>): T[] => [
    ...new Set(ids.map((id) => from.get(id)).filter((x): x is T => x !== undefined)),
  ]
  const topics: Topic[] = []
  for (const shape of shapes) {
    const defs = pick(shape.definitions, defByKey)
    const answers = pick(shape.answers, defByKey)
    const decs = pick(shape.decisions, decById)
    const mems = pick(shape.memory, memById).filter(
      (m) => m.item.state !== 'retired' && !m.item.dismissed,
    )
    const size = defs.length + answers.length + decs.length + mems.length
    if (size === 0) continue
    const disagreements = disagreementsOf(decs, mems)
    const agentsUse = agentsUseOf(shape.family, decs, defs)
    const state: TopicState =
      disagreements.some((d) => d.why === 'conflict') || mems.some((m) => m.item.disputed)
        ? 'conflict'
        : decs.some((d) => !d.decision?.binding)
          ? 'waiting'
          : agentsUse?.agreed
            ? 'agreed'
            : 'not_reviewed'
    topics.push({
      id: shape.id,
      name: shape.name,
      aliases: shape.family ? [] : aliasesOf(shape.name, defs),
      area: shape.area,
      state,
      definitions: defs,
      answers,
      decisions: decs,
      memory: mems,
      disagreements,
      agentsUse,
      needsYou: decs.some((d) => d.needsAction) || mems.some((m) => m.needsAction),
      size,
      duplicates: mems
        .filter((m) =>
          decs.some((d) => d.title.trim().toLowerCase() === m.title.trim().toLowerCase()),
        )
        .map((m) => m.item.id),
      related: shape.related,
      family: shape.family,
    })
  }
  const kept = new Set(topics.map((t) => t.id))
  for (const t of topics) t.related = t.related.filter((id) => kept.has(id))
  return topics.sort(
    (a, b) => ORDER[a.state] - ORDER[b.state] || b.size - a.size || a.name.localeCompare(b.name),
  )
}

export function familyLine(t: Pick<Topic, 'definitions'>): string {
  const names = t.definitions.map((d) => d.name)
  const list =
    names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0]
  return `${names.length} related measures: ${list}.`
}

export const topicHref = (id: string) => `/knowledge/topics/${encodeURIComponent(id)}`

export const OUT_OF_DATE_FLAG = 'Out of date'
export const NO_OWNER_FLAG = 'No owner yet'

export function topicFlags(t: Topic): string[] {
  const flags: string[] = []
  if (t.disagreements.some((d) => d.why === 'settled')) flags.push(OUT_OF_DATE_FLAG)
  if (topicOwners(t).length === 0) flags.push(NO_OWNER_FLAG)
  return flags
}

export function topicOwners(t: Pick<Topic, 'definitions' | 'decisions'>): string[] {
  const owners = t.definitions.map((d) => d.owner).filter((o): o is string => Boolean(o))
  const deciders = t.decisions
    .filter((d) => d.decision?.binding)
    .map((d) => d.decider)
    .filter((o): o is string => Boolean(o))
  return [...new Set(owners.length ? owners : deciders)]
}
