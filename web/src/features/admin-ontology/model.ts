import type { TypeDefs } from './api'

export type TypeKind = 'entity' | 'relationship'

export interface Types {
  nodes: TypeDefs
  edges: TypeDefs
}

export interface Example {
  quote: string
  document: string
}

export const EXAMPLE_KEY = 'builder_example'
export const ACCEPTED_KEY = 'builder_accepted'

export const STEPS = [
  { id: 'goal', label: 'Goal' },
  { id: 'sample', label: 'Sample' },
  { id: 'proposal', label: 'Proposal' },
  { id: 'review', label: 'Review' },
  { id: 'test', label: 'Test' },
  { id: 'publish', label: 'Publish' },
] as const

export type StepId = (typeof STEPS)[number]['id']

export function stepId(value: unknown): StepId {
  return STEPS.find((step) => step.id === value)?.id ?? 'goal'
}

export const EXAMPLE_QUESTIONS = [
  'Which customers does a document mention, and what did we agree with each of them?',
  'Who is responsible for each system or service?',
  'Which decisions were made, when, and by whom?',
  'Which projects depend on a given product or supplier?',
  'What risks or open problems are recorded, and who owns them?',
  'Which people have worked on a given topic?',
] as const

export const TERMS = [
  {
    label: 'Ontology',
    value:
      'The shared list of entity types and relationship types, with what is stored about each, that the graph looks for.',
  },
  {
    label: 'Entity type',
    value:
      'A kind of thing your documents talk about and people ask about on its own, such as a customer or a system.',
  },
  {
    label: 'Relationship type',
    value:
      'A named, one-way connection between two entity types, such as a system being owned by a team.',
  },
  {
    label: 'Attribute',
    value: 'A value stored about one thing or one connection, such as a contract’s end date.',
  },
  {
    label: 'Controlled vocabulary',
    value:
      'A named list of allowed values that several attributes share, so the same answer is always spelled the same way.',
  },
  {
    label: 'Convention',
    value:
      'A rule written in an imported ontology file that applies to every type, such as how to name things; the import report names it, and publishing from this page leaves it out.',
  },
  {
    label: 'Why a new type costs more than a new attribute',
    value:
      'Documents already read never looked for a new type, so finding it means paying the model to read them again, while a new attribute only adds detail to something already found and can usually wait for the next change of a document.',
  },
  {
    label: 'Knowledge Graph',
    value:
      'The things and connections found in your documents, each backed by a quote and shown only to people who may read it.',
  },
  {
    label: 'Claim extraction',
    value: 'The paid step in which the model reads documents against the published ontology.',
  },
  {
    label: 'Semantic model',
    value: 'The stored form a published ontology takes, listed with the other semantic models.',
  },
  {
    label: 'Sample',
    value: 'The few real documents the proposal reads and a test runs on.',
  },
  {
    label: 'Proposal',
    value:
      'The types the model drafts from the sample, which nobody uses until you review and publish them.',
  },
  {
    label: 'Dry run',
    value:
      'A test that shows what would be extracted from one document without writing anything to the graph.',
  },
  {
    label: 'Evidence',
    value: 'A sentence copied word for word from a document that supports what was extracted.',
  },
  {
    label: 'Re-read',
    value:
      'A run an admin starts that sends already read documents to the model again, after showing their count and estimated cost.',
  },
  {
    label: 'Ontology search map',
    value:
      'An optional setting that adds the other names of an entity type to a document search, without reading any document again.',
  },
] as const

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function typeDescription(spec: Record<string, unknown>): string {
  return text(spec.description)
}

export function isAccepted(spec: Record<string, unknown>): boolean {
  return spec[ACCEPTED_KEY] === true
}

export function exampleOf(spec: Record<string, unknown>): Example | null {
  const raw = spec[EXAMPLE_KEY] as Partial<Example> | undefined
  return raw && typeof raw.quote === 'string' && raw.quote
    ? { quote: raw.quote, document: text(raw.document) }
    : null
}

export function synonymsOf(spec: Record<string, unknown>): string[] {
  return Array.isArray(spec.synonyms) ? spec.synonyms.map(String) : []
}

function attributesOf(spec: Record<string, unknown>): [string, Record<string, unknown>][] {
  const attrs = spec.attrs
  if (!attrs || typeof attrs !== 'object') return []
  return Object.entries(attrs as TypeDefs)
    .map(([name, value]): [string, Record<string, unknown>] => [name, value ?? {}])
    .sort(([a], [b]) => a.localeCompare(b))
}

export function attributeSummary(spec: Record<string, unknown>): string {
  return attributesOf(spec)
    .map(([name, value]) => `${name} (${text(value.type) || 'string'})`)
    .join(', ')
}

export function allowedValues(spec: Record<string, unknown>): string[] {
  return attributesOf(spec).flatMap(([name, value]) =>
    Array.isArray(value.enum) && value.enum.length > 0
      ? [`${name}: ${value.enum.map(String).join(', ')}`]
      : [],
  )
}

export function attrsToText(attrs: unknown): string {
  return attributesOf({ attrs })
    .map(([name, value]) => `${name}:${text(value.type) || 'string'}`)
    .join(', ')
}

export function textToAttrs(value: string, previous: unknown): TypeDefs {
  const before = previous && typeof previous === 'object' ? (previous as TypeDefs) : {}
  const attrs: TypeDefs = {}
  for (const part of value.split(',')) {
    const [rawName, rawType] = part.split(':')
    const name = rawName?.trim()
    if (!name) continue
    attrs[name] = { ...before[name], type: rawType?.trim() || 'string' }
  }
  return attrs
}

export interface TypeForm {
  name: string
  description: string
  attributes: string
  synonyms: string
  src: string
  dst: string
  evidence: boolean
}

export function formOf(name: string, spec: Record<string, unknown>): TypeForm {
  return {
    name,
    description: typeDescription(spec),
    attributes: attrsToText(spec.attrs),
    synonyms: synonymsOf(spec).join(', '),
    src: String(spec.src ?? ''),
    dst: String(spec.dst ?? ''),
    evidence: spec.evidence_required !== false,
  }
}

export function specOf(
  kind: TypeKind,
  form: TypeForm,
  opened: TypeForm | null,
  previous: Record<string, unknown>,
): Record<string, unknown> {
  const edited = (key: keyof TypeForm) => opened === null || form[key] !== opened[key]
  const spec: Record<string, unknown> = { ...previous }
  if (edited('description')) spec.description = form.description.trim()
  if (edited('attributes')) {
    const attrs = textToAttrs(form.attributes, previous.attrs)
    if (Object.keys(attrs).length > 0 || previous.attrs !== undefined) spec.attrs = attrs
  }
  if (kind === 'entity') {
    const synonyms = form.synonyms
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean)
    if (edited('synonyms') && (synonyms.length > 0 || previous.synonyms !== undefined))
      spec.synonyms = synonyms
    return spec
  }
  if (edited('src')) spec.src = form.src.trim()
  if (edited('dst')) spec.dst = form.dst.trim()
  if (edited('evidence')) spec.evidence_required = form.evidence
  return spec
}

function stable(value: unknown): string {
  return JSON.stringify(value, (_key, inner: unknown) =>
    inner && typeof inner === 'object' && !Array.isArray(inner)
      ? Object.fromEntries(Object.entries(inner).sort(([a], [b]) => a.localeCompare(b)))
      : inner,
  )
}

function definitionText(definition: Record<string, unknown>): string {
  const parts = Object.entries(definition)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => {
      if (key === 'enum' && Array.isArray(value))
        return `allowed values ${value.map(String).join(', ')}`
      return `${key} ${typeof value === 'string' ? value : JSON.stringify(value)}`
    })
  return parts.join('; ') || 'nothing set'
}

export interface AttributeConflict {
  name: string
  kept: string
  lost: string
}

export function attributeConflicts(
  types: Types,
  kind: TypeKind,
  from: string,
  into: string,
): AttributeConflict[] {
  const defs = kind === 'entity' ? types.nodes : types.edges
  const source = Object.fromEntries(attributesOf(defs[from] ?? {}))
  return attributesOf(defs[into] ?? {}).flatMap(([name, kept]) => {
    const lost = source[name]
    if (!lost || stable(lost) === stable(kept)) return []
    return [{ name, kept: definitionText(kept), lost: definitionText(lost) }]
  })
}

export function publishable(defs: TypeDefs): TypeDefs {
  return Object.fromEntries(
    Object.entries(defs).map(([name, spec]) => [
      name,
      Object.fromEntries(
        Object.entries(spec ?? {}).filter(([key]) => key !== EXAMPLE_KEY && key !== ACCEPTED_KEY),
      ),
    ]),
  )
}

function replaceKey(
  defs: TypeDefs,
  from: string | null,
  to: string,
  spec: Record<string, unknown>,
): TypeDefs {
  if (from === null || !Object.hasOwn(defs, from)) return { ...defs, [to]: spec }
  return Object.fromEntries(
    Object.entries(defs).map(([name, value]) => (name === from ? [to, spec] : [name, value])),
  )
}

function repoint(edges: TypeDefs, from: string, to: string): TypeDefs {
  return Object.fromEntries(
    Object.entries(edges).map(([name, spec]) => [
      name,
      {
        ...spec,
        ...(spec?.src === from ? { src: to } : {}),
        ...(spec?.dst === from ? { dst: to } : {}),
      },
    ]),
  )
}

function without(defs: TypeDefs, names: readonly string[]): TypeDefs {
  return Object.fromEntries(Object.entries(defs).filter(([name]) => !names.includes(name)))
}

export function saveType(
  types: Types,
  kind: TypeKind,
  previousName: string | null,
  name: string,
  spec: Record<string, unknown>,
): Types {
  if (kind === 'relationship') {
    return { ...types, edges: replaceKey(types.edges, previousName, name, spec) }
  }
  const nodes = replaceKey(types.nodes, previousName, name, spec)
  const renamed = previousName !== null && previousName !== name
  return { nodes, edges: renamed ? repoint(types.edges, previousName, name) : types.edges }
}

export function mergeTypes(types: Types, kind: TypeKind, from: string, into: string): Types {
  const defs = kind === 'entity' ? types.nodes : types.edges
  const source = defs[from]
  const target = defs[into]
  if (!source || !target || from === into) return types
  const merged: Record<string, unknown> = { ...target }
  const attrs = { ...(source.attrs as TypeDefs), ...(target.attrs as TypeDefs) }
  if (Object.keys(attrs).length > 0) merged.attrs = attrs
  if (kind === 'relationship') {
    return { ...types, edges: without({ ...types.edges, [into]: merged }, [from]) }
  }
  const synonyms = [...new Set([...synonymsOf(target), from, ...synonymsOf(source)])].filter(
    (name) => name !== into,
  )
  merged.synonyms = synonyms
  return {
    nodes: without({ ...types.nodes, [into]: merged }, [from]),
    edges: repoint(types.edges, from, into),
  }
}

export interface Removed extends Types {
  entitiesBefore: string[]
}

export function dropType(
  types: Types,
  kind: TypeKind,
  name: string,
): { types: Types; removed: Removed } {
  const edgeNames =
    kind === 'relationship'
      ? [name]
      : Object.entries(types.edges)
          .filter(([, spec]) => spec?.src === name || spec?.dst === name)
          .map(([edge]) => edge)
  const nodeNames = kind === 'entity' ? [name] : []
  const pick = (defs: TypeDefs, names: string[]) =>
    Object.fromEntries(Object.entries(defs).filter(([key]) => names.includes(key)))
  return {
    types: { nodes: without(types.nodes, nodeNames), edges: without(types.edges, edgeNames) },
    removed: {
      nodes: pick(types.nodes, nodeNames),
      edges: pick(types.edges, edgeNames),
      entitiesBefore: Object.keys(types.nodes),
    },
  }
}

export interface Skipped {
  name: string
  missing: string[]
}

export function restoreTypes(types: Types, removed: Removed): { types: Types; skipped: Skipped[] } {
  const nodes = { ...removed.nodes, ...types.nodes }
  const edges: TypeDefs = {}
  const skipped: Skipped[] = []
  for (const [name, spec] of Object.entries(removed.edges)) {
    const missing = [...new Set([spec?.src, spec?.dst].map(String))].filter(
      (end) => removed.entitiesBefore.includes(end) && !Object.hasOwn(nodes, end),
    )
    if (missing.length > 0) skipped.push({ name, missing })
    else edges[name] = spec
  }
  return { types: { nodes, edges: { ...edges, ...types.edges } }, skipped }
}
