export type AskContextKind =
  | 'artifact'
  | 'agent'
  | 'table'
  | 'collection'
  | 'document'
  | 'metric'
  | 'data_app'
  | 'code'

export interface AskContext {
  kind: AskContextKind
  id: string
  label: string
}

const KINDS = new Set<AskContextKind>([
  'artifact',
  'agent',
  'table',
  'collection',
  'document',
  'metric',
  'data_app',
  'code',
])

export const ASK_CONTEXT_NOUN: Record<AskContextKind, string> = {
  artifact: 'artifact',
  agent: 'agent',
  table: 'table',
  collection: 'collection',
  document: 'document',
  metric: 'metric',
  data_app: 'app',
  code: 'code',
}

const MAX_LABEL = 80

function clean(text: string | null | undefined): string {
  const flat = (text ?? '').replace(/\s+/g, ' ').trim()
  return flat.length > MAX_LABEL ? `${flat.slice(0, MAX_LABEL - 1).trimEnd()}…` : flat
}

function declared(doc: Document): AskContext | null {
  const host = doc.querySelector<HTMLElement>('[data-ask-context]')
  if (!host) return null
  try {
    const parsed = JSON.parse(host.dataset.askContext ?? '') as Partial<AskContext>
    if (!parsed.kind || !KINDS.has(parsed.kind) || typeof parsed.id !== 'string' || !parsed.id) {
      return null
    }
    return { kind: parsed.kind, id: parsed.id, label: clean(parsed.label) || parsed.id }
  } catch {
    return null
  }
}

function heading(doc: Document): string {
  const h1 = doc.querySelector('main h1, [role="main"] h1, h1')
  return clean(h1?.textContent)
}

function segment(value: string | undefined): string {
  if (!value) return ''
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

function fromPath(path: string, search: URLSearchParams): Omit<AskContext, 'label'> | null {
  const parts = path.split('/').filter(Boolean).map(segment)
  if (parts[0] === 'artifacts' && parts[1] && parts[1] !== 'new')
    return { kind: 'artifact', id: parts[1] }
  if (parts[0] === 'catalog' && parts[1] === 't' && parts[2]) return { kind: 'table', id: parts[2] }
  if (parts[0] === 'library' && parts[1] && parts[2] === 'f' && parts[3]) {
    return { kind: 'document', id: parts[3] }
  }
  if (parts[0] === 'library' && parts[1] && parts.length === 2)
    return { kind: 'collection', id: parts[1] }
  if (parts[0] === 'metric-catalog' && parts.length > 1)
    return { kind: 'metric', id: parts.slice(1).join('/') }
  if (parts[0] === 'apps' && parts[1] === 'view' && parts[2] && parts.length === 3) {
    const tab = search.get('tab')
    return { kind: 'data_app', id: tab ? `${parts[2]}/${tab}` : parts[2] }
  }
  if (parts[0] === 'agents' && parts.length === 1 && search.get('open')) {
    return { kind: 'agent', id: search.get('open') ?? '' }
  }
  return null
}

export function readAskContext(
  doc: Document = document,
  loc: Location = window.location,
): AskContext | null {
  const explicit = declared(doc)
  if (explicit) return explicit
  const found = fromPath(loc.pathname, new URLSearchParams(loc.search))
  if (!found || !found.id) return null
  return { ...found, label: heading(doc) || found.id }
}

export function askContextLine(context: AskContext): string {
  return `About the ${ASK_CONTEXT_NOUN[context.kind]} “${context.label}” (${context.kind} id: ${context.id})`
}

export function withAskContext(question: string, context: AskContext | null): string {
  const text = question.trim()
  if (!context || !text) return text
  return `${askContextLine(context)}\n\n${text}`
}
