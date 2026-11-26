import type { JsonValue } from '../../api/chatFrames'
import { askInChat } from '../../patterns/askHandoff'
import { pluralWord } from '../../patterns/pluralize'
import { withoutFence } from './factsScope'
import { MAX_STATE } from './genui/viewContext'
import type { ToolPart } from './model'
import { plainToolName } from './stepLabels'
import { unwrapped } from './toolText'

export interface FoundDocument {
  key: string
  fileId: string
  name: string
  url: string | null
  snippet: string
  nameOnly: boolean
  folder: string
  collectionSlug: string
  collection: string
}

const DOCUMENT_TOOLS: ReadonlySet<string> = new Set(['collections_search'])

const SNIPPET_CHARS = 180

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: JsonValue | undefined) =>
  typeof value === 'string' ? withoutFence(value).trim() : ''

const httpUrl = (value: JsonValue | undefined) => {
  const url = text(value)
  return /^https?:\/\//i.test(url) ? url : null
}

export const folderLabel = (path: string) =>
  path
    .split('/')
    .map((part) => part.trim())
    .filter(Boolean)
    .join(' › ')

const folderOf = (value: JsonValue | undefined, name: string) => {
  const parts = text(value).split('/').filter(Boolean)
  if (parts.length > 0 && parts[parts.length - 1] === name) parts.pop()
  return folderLabel(parts.join('/'))
}

const snippetOf = (value: JsonValue | undefined) => {
  const line = text(value)
    .replace(/^#{1,6}\s+(.*)$/gm, '$1 ·')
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
    const nameOnly =
      hit.matched_on === undefined ? hit.confidence === 'low' : hit.matched_on === 'filename'
    const previous = seen.get(key)
    if (previous && !(previous.nameOnly && !nameOnly)) continue
    seen.set(key, {
      key,
      fileId: text(hit.file_id),
      name,
      url: httpUrl(hit.source_url),
      snippet: snippetOf(hit.text),
      folder: folderOf(hit.path, name),
      collectionSlug: text(hit.collection_slug),
      collection: text(hit.collection_name),
      nameOnly,
    })
  }
  return [...seen.values()].sort((a, b) => Number(a.nameOnly) - Number(b.nameOnly))
}

export const documentLinksPlain = (documents: readonly FoundDocument[]) =>
  documents
    .filter((document) => document.url)
    .map((document) => `${document.name} – ${document.url}`)
    .join('\n')

export const documentLinks = (documents: readonly FoundDocument[]) =>
  documents
    .filter((document) => document.url)
    .map((document) => `- [${document.name}](${document.url})`)
    .join('\n')

const chosenFileLabel = (document: FoundDocument) =>
  [document.collection, document.folder, document.name].filter(Boolean).join(' › ')

const FILE_RECORD_MAX = 300

const chosenFileRecord = (document: FoundDocument) => {
  const full = chosenFileLabel(document)
  if (full.length <= FILE_RECORD_MAX) return full
  const short = [document.collection, '…', document.name].filter(Boolean).join(' › ')
  if (short.length <= FILE_RECORD_MAX) return short
  return Array.from(document.name)
    .slice(0, FILE_RECORD_MAX / 2)
    .join('')
}

const SEPARATOR = ' · '

const withinLimit = (labels: readonly string[]) => {
  const all = labels.join(SEPARATOR)
  if (all.length <= MAX_STATE) return all
  const kept: string[] = []
  for (const label of labels) {
    const more = `${SEPARATOR}and ${labels.length - kept.length - 1} more not listed`
    if ([...kept, label].join(SEPARATOR).length + more.length > MAX_STATE) break
    kept.push(label)
  }
  return `${kept.join(SEPARATOR)}${SEPARATOR}and ${labels.length - kept.length} more not listed`
}

const chosenFilesList = (documents: readonly FoundDocument[]) => {
  const placed = documents.map(chosenFileLabel).join(SEPARATOR)
  if (placed.length <= MAX_STATE) return placed
  return withinLimit(documents.map((document) => document.name))
}

export const chosenFilesContext = (documents: readonly FoundDocument[]) => ({
  title:
    documents.length === 1
      ? (documents[0]?.name ?? 'Chosen file')
      : `${documents.length} chosen files`,
  state: chosenFilesList(documents),
})

export const askAboutFilesLead = (documents: readonly FoundDocument[]) =>
  pluralWord(documents.length, 'About this file:', 'About these files:')

export const askAboutFilesInChat = (documents: readonly FoundDocument[]) =>
  askInChat(
    `${askAboutFilesLead(documents)} `,
    [],
    {
      kind: 'documents',
      title: chosenFilesContext(documents).title,
      files: documents.map(chosenFileRecord),
    },
    false,
    null,
    true,
  )
