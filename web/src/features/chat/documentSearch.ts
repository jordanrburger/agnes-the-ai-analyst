import type { JsonValue } from '../../api/chatFrames'
import { pluralize } from '../../patterns/pluralize'
import type { AnswerExtra } from './answerTables'
import { documentsOf, folderLabel, strength, type FoundDocument } from './foundDocuments'
import type { ToolPart } from './model'
import { isDocumentSearch, searchOutcomeOf, type SearchOutcome } from './searchOutcome'
import { unwrapped } from './toolText'

export interface SearchedIn {
  count: number
  names: string[]
  folders: string[]
  formats?: string[]
}

export interface DocumentSearch {
  documents: FoundDocument[]
  outcome: SearchOutcome | null
  searchedIn: SearchedIn | null
  tried: string
}

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const searchedInOf = (part: ToolPart): SearchedIn | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  const value = unwrapped(part.result)
  const where = isRecord(value) ? value.searched_in : undefined
  if (!isRecord(where) || typeof where.count !== 'number' || where.count < 1) return null
  return {
    count: Math.floor(where.count),
    names: Array.isArray(where.names)
      ? where.names.filter((name): name is string => typeof name === 'string' && name !== '')
      : [],
    folders:
      typeof where.path_prefix === 'string' && where.path_prefix.trim()
        ? [where.path_prefix.trim()]
        : [],
    ...(Array.isArray(where.formats) && where.formats.length > 0
      ? {
          formats: where.formats.filter(
            (format): format is string => typeof format === 'string' && format !== '',
          ),
        }
      : {}),
  }
}

const onlyFormats = (where: SearchedIn) =>
  where.formats?.length
    ? ` (${where.formats.map((format) => format.toUpperCase()).join(', ')} only)`
    : ''

export const searchedInText = (where: SearchedIn): string =>
  `${scopeText(where)}${onlyFormats(where)}`

const scopeText = (where: SearchedIn): string => {
  const folders = where.folders.map(folderLabel)
  if (folders.length === 1) return `Searched ${folders[0]}`
  if (folders.length === 2) return `Searched ${folders[0]} and ${folders[1]}`
  if (folders.length > 2)
    return `Searched ${folders[0]}, ${folders[1]} and ${folders.length - 2} more`
  if (where.names.length === 0) return `Searched ${pluralize(where.count, 'collection')}`
  if (where.count <= where.names.length) return `Searched ${where.names.join(', ')}`
  const shown = where.names.slice(0, 2)
  return `Searched ${shown.join(', ')} and ${where.count - shown.length} more`
}

const mergeSearchedIn = (all: readonly SearchedIn[]): SearchedIn | null => {
  if (all.length === 0) return null
  const names = [...new Set(all.flatMap((where) => where.names))].sort()
  const scoped = all.every((where) => where.folders.length > 0)
  const formatsKey = (where: SearchedIn) => [...(where.formats ?? [])].sort().join(',')
  const first = all[0]?.formats ?? []
  const narrowed =
    first.length > 0 && all.every((where) => formatsKey(where) === formatsKey(all[0] ?? where))
  return {
    count: Math.max(...all.map((where) => where.count), names.length),
    names,
    folders: scoped ? [...new Set(all.flatMap((where) => where.folders))] : [],
    ...(narrowed ? { formats: first } : {}),
  }
}

export const documentSearchOf = (
  parts: readonly ToolPart[],
  settled: boolean,
): DocumentSearch | null => {
  const searches = parts.filter(isDocumentSearch)
  if (searches.length === 0) return null
  const documents = new Map<string, FoundDocument>()
  for (const part of searches) {
    for (const document of documentsOf(part)) {
      const previous = documents.get(document.key)
      if (!previous || strength(document) < strength(previous))
        documents.set(document.key, document)
    }
  }
  const found = [...documents.values()].sort((a, b) => strength(a) - strength(b))
  const outcome = settled && found.length === 0 ? searchOutcomeOf(parts) : null
  if (found.length === 0 && !outcome) return null
  const searchedIn = mergeSearchedIn(
    searches.map(searchedInOf).filter((where): where is SearchedIn => where !== null),
  )
  const tried =
    searches
      .map((part) =>
        typeof part.args.path_prefix === 'string' ? part.args.path_prefix.trim() : '',
      )
      .filter(Boolean)
      .at(-1) ?? ''
  return { documents: found, outcome, searchedIn, tried }
}

export const withDocumentSearch = (
  extras: ReadonlyMap<string, AnswerExtra[]>,
  segments: readonly { key: string; parts: readonly ToolPart[] }[],
  settled: boolean,
): Map<string, AnswerExtra[]> => {
  const out = new Map<string, AnswerExtra[]>(
    [...extras].flatMap(([key, shown]) => {
      const kept = shown.filter((extra) => extra.kind !== 'documents')
      return kept.length > 0 ? [[key, kept] as const] : []
    }),
  )
  const search = documentSearchOf(
    segments.flatMap((segment) => segment.parts),
    settled,
  )
  const home = segments.find((segment) => segment.parts.some(isDocumentSearch))
  if (!search || !home) return out
  out.set(home.key, [
    { kind: 'documents', key: `${home.key}-documents`, search },
    ...(out.get(home.key) ?? []),
  ])
  return out
}

export type DocumentSearchResponse =
  | { ok: true; value: unknown }
  | { ok: false; status: number; detail: unknown }

export const documentSearchFromResponse = (
  args: { query: string; path_prefix?: string; collection_id?: string },
  response: DocumentSearchResponse,
): DocumentSearch | null => {
  const part: ToolPart = response.ok
    ? {
        type: 'tool',
        tool: 'collections_search',
        tool_use_id: 'library-search',
        state: 'output-available',
        args,
        result: JSON.parse(JSON.stringify(response.value ?? null)) as JsonValue,
      }
    : {
        type: 'tool',
        tool: 'collections_search',
        tool_use_id: 'library-search',
        state: 'output-error',
        args,
        result: `${response.status} ${JSON.stringify(response.detail ?? '')}`,
      }
  return documentSearchOf([part], true)
}
