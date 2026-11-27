import type { JsonValue } from '../../api/chatFrames'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { documentsOf } from './foundDocuments'
import type { ToolPart } from './model'
import { plainToolName } from './stepLabels'
import { unwrapped } from './toolText'

export type SearchOutcome =
  | { kind: 'failed'; retry: boolean }
  | { kind: 'partial' }
  | { kind: 'syncing'; collections: number; syncing: number; names: string[] }
  | { kind: 'no_match'; collections: number }
  | { kind: 'no_access' }

const DOCUMENT_SEARCH = 'collections_search'

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const count = (value: JsonValue | undefined) =>
  typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0

const resultText = (result: JsonValue | undefined) => {
  if (result === undefined || result === null) return ''
  const value = unwrapped(result)
  return typeof value === 'string' ? value : JSON.stringify(value)
}

const RETRYABLE =
  /search_unavailable|timed? ?out|timeout|deadline|^\W*5\d\d\b|service unavailable|bad gateway|Error executing tool/i

const REFUSED =
  /(?:^|\W)(?:400|401|403|404|409|422)\b|forbidden|not found|permission|access denied|unauthori[sz]ed|invalid argument/i

const RANK: Readonly<Record<SearchOutcome['kind'], number>> = {
  failed: 5,
  partial: 4,
  syncing: 3,
  no_match: 2,
  no_access: 1,
}

const outcomeOfSearch = (part: ToolPart): SearchOutcome | null => {
  if (part.stopped || part.approval) return null
  if (part.state === 'output-error') {
    const text = resultText(part.result)
    if (/no_usable_term/.test(text)) return null
    if (/capped_no_match/.test(text)) return { kind: 'partial' }
    return { kind: 'failed', retry: !REFUSED.test(text) && RETRYABLE.test(text) }
  }
  if (part.state !== 'output-available' || part.result === undefined) return null
  const value = unwrapped(part.result)
  if (!isRecord(value) || !Array.isArray(value.results) || value.results.length > 0) return null
  if (value.candidates_capped === true && value.truncated_source !== 'filename') {
    return { kind: 'partial' }
  }
  const collections = count(value.searched_collections)
  if (collections === 0 && value.searched_collections !== undefined) {
    return typeof part.args.collection_id === 'string' && part.args.collection_id
      ? null
      : { kind: 'no_access' }
  }
  const syncing = count(value.still_indexing)
  if (syncing > 0) {
    const names = Array.isArray(value.still_indexing_names)
      ? value.still_indexing_names.filter(
          (name): name is string => typeof name === 'string' && name !== '',
        )
      : []
    return { kind: 'syncing', collections, syncing, names }
  }
  return { kind: 'no_match', collections }
}

export const isDocumentSearch = (part: ToolPart) => plainToolName(part.tool) === DOCUMENT_SEARCH

const foundChunks = (part: ToolPart) => {
  if (plainToolName(part.tool) !== 'knowledge_search' || part.state !== 'output-available')
    return false
  const value = part.result === undefined ? undefined : unwrapped(part.result)
  return (
    isRecord(value) &&
    Array.isArray(value.results) &&
    value.results.some((hit) => isRecord(hit) && hit.type === 'chunk')
  )
}

const worstOf = (outcomes: readonly SearchOutcome[]) =>
  outcomes.reduce<SearchOutcome | null>((worst, outcome) => {
    if (worst?.kind === 'failed' && outcome.kind === 'failed')
      return { kind: 'failed', retry: worst.retry || outcome.retry }
    return !worst || RANK[outcome.kind] > RANK[worst.kind] ? outcome : worst
  }, null)

export const searchOutcomeOf = (parts: readonly ToolPart[]): SearchOutcome | null => {
  const searches = parts.filter(isDocumentSearch)
  if (searches.length === 0) return null
  if (searches.some((part) => documentsOf(part).length > 0) || parts.some(foundChunks)) return null
  const outcomes = searches.flatMap((part) => {
    const outcome = outcomeOfSearch(part)
    return outcome ? [{ outcome, ran: part.state === 'output-available' }] : []
  })
  const ran = outcomes.filter((entry) => entry.ran).map((entry) => entry.outcome)
  return worstOf(ran.length > 0 ? ran : outcomes.map((entry) => entry.outcome))
}

const syncingWho = (outcome: { syncing: number; names: string[] }) =>
  outcome.names.length === 0
    ? pluralize(outcome.syncing, 'collection is', 'collections are')
    : outcome.names.length < outcome.syncing
      ? `${outcome.names.join(', ')} and ${outcome.syncing - outcome.names.length} more are`
      : `${outcome.names.join(', ')} ${pluralWord(outcome.names.length, 'is', 'are')}`

export const searchOutcomeCopy = (
  outcome: SearchOutcome,
): { tone: 'warn' | 'info'; title: string; body: string } => {
  switch (outcome.kind) {
    case 'failed':
      return {
        tone: 'warn',
        title: 'Couldn’t search your documents',
        body: 'The search failed, so nothing was checked. The file may still be there.',
      }
    case 'partial':
      return {
        tone: 'warn',
        title: 'Search stopped early',
        body: 'It only got through part of your documents. Try more specific words or name the folder.',
      }
    case 'syncing':
      return {
        tone: 'info',
        title: 'Some documents aren’t searchable yet',
        body: `${syncingWho(outcome)} still being indexed for the first time, so the file may be there. Try again later.`,
      }
    case 'no_match':
      return {
        tone: 'info',
        title: 'No matching documents',
        body: 'Nothing matched by content or file name. Try other words, or name the folder it should be in.',
      }
    case 'no_access':
      return {
        tone: 'info',
        title: 'No documents to search',
        body: 'No document collections are shared with you yet. An admin can share them.',
      }
  }
}

export const retriesSearch = (outcome: SearchOutcome) => outcome.kind === 'failed' && outcome.retry
