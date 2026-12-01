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
  collectionId: string
  name: string
  title: string
  url: string | null
  snippet: string
  passage: string
  nameOnly: boolean
  partial: boolean
  folder: string
  collectionSlug: string
  collection: string
  modifiedAt: string | null
  modifiedBy: string | null
  page: number | null
  terms: readonly string[]
}

const DOCUMENT_TOOLS: ReadonlySet<string> = new Set(['collections_search'])

const SNIPPET_CHARS = 180

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: JsonValue | undefined) =>
  typeof value === 'string' ? withoutFence(value).trim() : ''

const pageOf = (value: JsonValue | undefined) =>
  typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : null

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

const withoutMarkdown = (name: string) => name.replace(/\.md$/i, '')
const stemOf = (name: string) => name.replace(/\.[a-z0-9]{2,5}$/i, '')
const CONVERTED_COPY = /\.(?:pdf|docx?|pptx?|xlsx?|odt|odp|ods|rtf|html?|eml|msg|csv|txt)\.md$/i

const titleOf = (path: JsonValue | undefined, name: string) => {
  const leaf = text(path).split('/').filter(Boolean).at(-1) ?? ''
  const stored = withoutMarkdown(name)
  if (leaf && leaf !== name && stemOf(leaf) === stored) return leaf
  return CONVERTED_COPY.test(name) ? stored : name
}

const folderOf = (value: JsonValue | undefined, name: string, title: string) => {
  const parts = text(value).split('/').filter(Boolean)
  const leaf = parts[parts.length - 1]
  if (leaf === name || leaf === title) parts.pop()
  return folderLabel(parts.join('/'))
}

const PAGE_BREAK = /\n\s*---\s*\n|<!--\s*slide number:/i

const PASSAGE_CHARS = 300
const PASSAGE_MIN_CHARS = 40

const STOP_WORDS: ReadonlySet<string> = new Set([
  'about',
  'and',
  'are',
  'does',
  'for',
  'from',
  'has',
  'have',
  'how',
  'into',
  'our',
  'that',
  'the',
  'their',
  'this',
  'was',
  'were',
  'what',
  'when',
  'where',
  'which',
  'who',
  'why',
  'with',
  'your',
])

export const searchTerms = (query: string): string[] => [
  ...new Set(
    (
      query
        .normalize('NFC')
        .toLowerCase()
        .match(/[\p{L}\p{N}]{3,}/gu) ?? []
    ).filter((word) => !STOP_WORDS.has(word)),
  ),
]

const WORD = /[\p{L}\p{N}]+/gu

const wordsOf = (value: string) => value.toLowerCase().match(WORD) ?? []

const QUERY_FILLER: ReadonlySet<string> = new Set([
  'a',
  'about',
  'an',
  'and',
  'any',
  'are',
  'as',
  'at',
  'be',
  'by',
  'can',
  'do',
  'does',
  'file',
  'find',
  'for',
  'from',
  'get',
  'give',
  'has',
  'have',
  'how',
  'i',
  'in',
  'is',
  'it',
  'its',
  'me',
  'my',
  'of',
  'on',
  'or',
  'our',
  'please',
  'show',
  'tell',
  'that',
  'the',
  'their',
  'there',
  'these',
  'this',
  'to',
  'was',
  'were',
  'what',
  'when',
  'where',
  'which',
  'who',
  'why',
  'with',
  'you',
  'your',
])

const coverageTerms = (query: string): string[] => [
  ...new Set(
    wordsOf(query.replace(/(?<=[\p{L}\p{N}])['’]s\b/giu, '')).filter(
      (word) => !QUERY_FILLER.has(word) && !STOP_WORDS.has(word),
    ),
  ),
]

const sentencesOf = (body: string) =>
  [...body.matchAll(/[^.!?\n]+[.!?]?/g)].map((match) => ({
    text: match[0],
    start: match.index,
    end: match.index + match[0].length,
  }))

const focusOf = (body: string, terms: readonly string[]) => {
  const pieces = sentencesOf(body)
  let best = -1
  let bestHits = 0
  pieces.forEach((piece, index) => {
    const lower = piece.text.toLowerCase()
    const hits = terms.filter((term) => lower.includes(term)).length
    if (hits > bestHits) {
      best = index
      bestHits = hits
    }
  })
  const first = pieces[best]
  if (!first) return { from: body, length: body.length }
  let end = first.end
  for (
    let next = best + 1;
    body.slice(first.start, end).trim().length < PASSAGE_MIN_CHARS && next < pieces.length;
    next += 1
  )
    end = pieces[next]?.end ?? end
  return { from: body.slice(first.start), length: end - first.start }
}

const clipped = (raw: string) => {
  const flat = raw.replace(/\s+/g, ' ').trim()
  if (flat.length <= PASSAGE_CHARS) return flat
  const cut = flat.slice(0, PASSAGE_CHARS)
  const space = cut.lastIndexOf(' ')
  return space > 0 ? cut.slice(0, space) : cut
}

const snippetOf = (value: JsonValue | undefined) => {
  const line = text(value)
    .normalize('NFC')
    .replace(/^#{1,6}\s+(.*)$/gm, '$1 ·')
    .replace(/(\*\*|__|`)/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return line.length > SNIPPET_CHARS ? `${line.slice(0, SNIPPET_CHARS - 1).trimEnd()}…` : line
}

const QUOTE_LEAD = 60
const QUOTE_BACK = 30

const startsSentence = (before: string, from: string) =>
  before.trim() === '' ||
  /\n\s*$/.test(before) ||
  (/(?<!\d)[.!?]\s*$/.test(before) &&
    /^\s+\p{Lu}|^\p{Lu}/u.test(from) &&
    /\s$|^\s/.test(before.slice(-1) + from.slice(0, 1)))

const quoteStartOf = (from: string, terms: readonly string[]) => {
  const lower = from.toLowerCase()
  const first = Math.min(...terms.map((term) => lower.indexOf(term)).filter((index) => index >= 0))
  if (!Number.isFinite(first) || first <= QUOTE_LEAD) return 0
  const cut = from.lastIndexOf(' ', first - QUOTE_BACK)
  return cut > 0 ? cut + 1 : first
}

const quoteOf = (body: string, from: string, start: number) => {
  if (start > 0) return `…${snippetOf(from.slice(start))}`
  const before = body.slice(0, body.length - from.length)
  return `${startsSentence(before, from) ? '' : '…'}${snippetOf(from)}`
}

export const strength = (document: FoundDocument) =>
  document.nameOnly ? 2 : document.partial ? 1 : 0

export const documentsOf = (part: ToolPart): FoundDocument[] => {
  if (part.state !== 'output-available' || !DOCUMENT_TOOLS.has(plainToolName(part.tool))) return []
  const value = part.result === undefined ? undefined : unwrapped(part.result)
  const hits = isRecord(value) && Array.isArray(value.results) ? value.results : []
  const query = typeof part.args.query === 'string' ? part.args.query : ''
  const terms = searchTerms(query)
  const wanted = coverageTerms(query)
  const seen = new Map<string, FoundDocument>()
  for (const hit of hits) {
    if (!isRecord(hit)) continue
    const name = text(hit.filename)
    if (!name) continue
    const key = text(hit.file_id) || name
    const nameOnly =
      hit.matched_on === undefined ? hit.confidence === 'low' : hit.matched_on === 'filename'
    const body = text(hit.text)
    const found = new Set(
      wordsOf([body, name, text(hit.path), text(hit.collection_name)].join(' ')),
    )
    const partial = !nameOnly && hit.truncated !== true && wanted.some((term) => !found.has(term))
    const previous = seen.get(key)
    if (
      previous &&
      !(previous.nameOnly && !nameOnly) &&
      !(previous.partial && !nameOnly && !partial)
    )
      continue
    const focus = focusOf(body, terms)
    const title = titleOf(hit.path, name)
    const quoteStart = body.length - focus.from.length
    const shift = quoteStartOf(focus.from, terms)
    const page = nameOnly || PAGE_BREAK.test(body.slice(0, quoteStart)) ? null : pageOf(hit.page)
    seen.set(key, {
      key,
      fileId: text(hit.file_id),
      collectionId: text(hit.corpus_id),
      name,
      title,
      url: httpUrl(hit.source_url),
      snippet: quoteOf(body, focus.from, shift),
      passage: nameOnly
        ? ''
        : clipped(focus.from.slice(shift < focus.length ? shift : 0, focus.length)),
      folder: folderOf(hit.path, name, title),
      collectionSlug: text(hit.collection_slug),
      collection: text(hit.collection_name),
      modifiedAt: text(hit.modified_at) || null,
      modifiedBy: text(hit.modified_by) || null,
      page,
      terms,
      nameOnly,
      partial,
    })
  }
  return [...seen.values()].sort((a, b) => strength(a) - strength(b))
}

const escaped = (word: string) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

export const matchedParts = (text: string, terms: readonly string[]) => {
  const words = [...terms].sort((a, b) => b.length - a.length).map(escaped)
  if (words.length === 0) return [{ text, match: false }]
  const pattern = new RegExp(
    `(?<![\\p{L}\\p{N}])(?:${words.join('|')})(?:es|s|['’]s)?(?![\\p{L}\\p{N}])`,
    'giu',
  )
  const parts: { text: string; match: boolean }[] = []
  let at = 0
  for (const found of text.matchAll(pattern)) {
    if (found.index > at) parts.push({ text: text.slice(at, found.index), match: false })
    parts.push({ text: found[0], match: true })
    at = found.index + found[0].length
  }
  if (at < text.length) parts.push({ text: text.slice(at), match: false })
  return parts
}

export const compactFolders = (documents: readonly FoundDocument[]) => {
  const byCollection = new Map<string, FoundDocument[]>()
  for (const document of documents)
    byCollection.set(document.collectionId, [
      ...(byCollection.get(document.collectionId) ?? []),
      document,
    ])
  const folders = new Map<string, string>()
  for (const group of byCollection.values()) {
    const paths = group.map((document) => (document.folder ? document.folder.split(' › ') : []))
    const shortest = Math.min(...paths.map((path) => path.length))
    let shared = 0
    while (
      group.length > 1 &&
      shared < shortest - 2 &&
      paths.every((path) => path[shared] === paths[0]?.[shared])
    )
      shared += 1
    group.forEach((document, index) =>
      folders.set(document.key, (paths[index] ?? []).slice(shared).join(' › ')),
    )
  }
  return folders
}

export const weaker = (document: FoundDocument) => document.nameOnly || document.partial

export const documentLinksPlain = (documents: readonly FoundDocument[]) =>
  documents
    .filter((document) => document.url)
    .map((document) => `${document.title} – ${document.url}`)
    .join('\n')

export const documentLinks = (documents: readonly FoundDocument[]) =>
  documents
    .filter((document) => document.url)
    .map((document) => `- [${document.title}](${document.url})`)
    .join('\n')

const chosenFileLabel = (document: FoundDocument) =>
  [document.collection, document.folder, document.title].filter(Boolean).join(' › ')

const FILE_RECORD_MAX = 300

const chosenFileRecord = (document: FoundDocument) => {
  const full = chosenFileLabel(document)
  if (full.length <= FILE_RECORD_MAX) return full
  const short = [document.collection, '…', document.title].filter(Boolean).join(' › ')
  if (short.length <= FILE_RECORD_MAX) return short
  return Array.from(document.title)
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
  return withinLimit(documents.map((document) => document.title))
}

export const chosenFilesContext = (documents: readonly FoundDocument[]) => ({
  title:
    documents.length === 1
      ? (documents[0]?.title ?? 'Chosen file')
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
