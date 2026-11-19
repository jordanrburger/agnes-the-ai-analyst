import type { JsonValue } from '../../api/chatFrames'
import type { ToolPart } from './model'
import { plainToolName } from './stepLabels'
import { unwrapped } from './toolText'

export interface FoundDocument {
  key: string
  name: string
  url: string | null
  snippet: string
  nameOnly: boolean
}

const DOCUMENT_TOOLS: ReadonlySet<string> = new Set(['collections_search'])

const SNIPPET_CHARS = 180

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: JsonValue | undefined) => (typeof value === 'string' ? value.trim() : '')

const httpUrl = (value: JsonValue | undefined) => {
  const url = text(value)
  return /^https?:\/\//i.test(url) ? url : null
}

const snippetOf = (value: JsonValue | undefined) => {
  const line = text(value)
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/(\*\*|__|`)/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return line.length > SNIPPET_CHARS ? `${line.slice(0, SNIPPET_CHARS - 1).trimEnd()}…` : line
}

export const documentsOf = (part: ToolPart): FoundDocument[] => {
  if (part.state !== 'output-available' || !DOCUMENT_TOOLS.has(plainToolName(part.tool))) return []
  const value = part.result === undefined ? undefined : unwrapped(part.result)
  const hits = isRecord(value) && Array.isArray(value.results) ? value.results : []
  const seen = new Map<string, FoundDocument>()
  for (const hit of hits) {
    if (!isRecord(hit)) continue
    const name = text(hit.filename)
    if (!name) continue
    const key = text(hit.file_id) || name
    if (seen.has(key)) continue
    seen.set(key, {
      key,
      name,
      url: httpUrl(hit.source_url),
      snippet: snippetOf(hit.text),
      nameOnly:
        hit.matched_on === undefined ? hit.confidence === 'low' : hit.matched_on === 'filename',
    })
  }
  return [...seen.values()].sort((a, b) => Number(a.nameOnly) - Number(b.nameOnly))
}

export const documentLinks = (documents: readonly FoundDocument[]) =>
  documents
    .filter((document) => document.url)
    .map((document) => `- [${document.name}](${document.url})`)
    .join('\n')
