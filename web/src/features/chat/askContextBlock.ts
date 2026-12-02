import { ASK_CONTEXT_NOUN, type AskContext, type AskContextKind } from '../../patterns/askContext'
import type { ResourceKind } from '../../patterns/ResourceChip'

const CONTEXT_LINE =
  /^About the (artifact|agent|table|collection|document|metric|app|code) “([^\n]+)” \((artifact|agent|table|collection|document|metric|data_app|code) id: ([^\n)]+)\)\n\n/

const isKind = (value: string): value is AskContextKind => value in ASK_CONTEXT_NOUN

export const splitAskContext = (text: string) => {
  const hit = CONTEXT_LINE.exec(text)
  const kind = hit?.[3] ?? ''
  if (!hit || !isKind(kind) || ASK_CONTEXT_NOUN[kind] !== hit[1]) return null
  const question = text.slice(hit[0].length)
  if (!question.trim()) return null
  const context: AskContext = { kind, label: hit[2] ?? '', id: (hit[4] ?? '').trim() }
  return { context, question }
}

export const askContextHref = (context: AskContext) => {
  const id = encodeURIComponent(context.id)
  switch (context.kind) {
    case 'artifact':
      return `/artifacts/${id}`
    case 'table':
      return `/catalog/t/${id}`
    case 'collection':
      return `/library/${id}`
    case 'metric':
      return `/metric-catalog/${context.id.split('/').map(encodeURIComponent).join('/')}`
    case 'agent':
      return `/agents?open=${id}`
    case 'data_app': {
      const [slug = '', tab] = context.id.split('/')
      return `/apps/view/${encodeURIComponent(slug)}${tab ? `?tab=${encodeURIComponent(tab)}` : ''}`
    }
    case 'document':
    case 'code':
      return ''
  }
}

export const askContextResource = (kind: AskContextKind): ResourceKind => {
  switch (kind) {
    case 'artifact':
    case 'data_app':
    case 'code':
      return 'app'
    case 'document':
      return 'data'
    default:
      return kind
  }
}
