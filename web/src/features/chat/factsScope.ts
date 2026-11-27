import type { JsonValue } from '../../api/chatFrames'
import type { MessagePart } from './model'
import { unwrapped } from './toolText'
import { pluralize } from '../../patterns/pluralize'

export interface FactsScope {
  documents: number
  collections: number
}

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const isClaimsTool = (tool: string): boolean => {
  const bare = tool.split('__').pop() ?? tool
  return bare === 'graph_claims' || bare === 'fact_claims'
}

export const claimsOf = (result: JsonValue | undefined): Record<string, JsonValue>[] => {
  if (result === undefined || result === null) return []
  const value = unwrapped(result)
  return isRecord(value) && Array.isArray(value.claims) ? value.claims.filter(isRecord) : []
}

export const factsScopeOf = (parts: readonly MessagePart[]): FactsScope | null => {
  const documents = new Set<string>()
  const collections = new Set<string>()
  parts.forEach((part) => {
    if (part.type !== 'tool' || !isClaimsTool(part.tool)) return
    claimsOf(part.result).forEach((claim) => {
      if (typeof claim.corpus_file_id === 'string' && claim.corpus_file_id) {
        documents.add(claim.corpus_file_id)
      }
      if (typeof claim.corpus_id === 'string' && claim.corpus_id) collections.add(claim.corpus_id)
    })
  })
  return documents.size > 0 ? { documents: documents.size, collections: collections.size } : null
}

export const factsScopeLine = ({ documents, collections }: FactsScope): string =>
  `Answered from ${pluralize(documents, 'document')} in ${pluralize(collections, 'collection')} you can access.`

export interface FactEvidence {
  quote: string
  document: string
  sourceUrl: string
}

export interface FactClaimsView {
  revealed: boolean
  claims: FactEvidence[]
}

const FENCED_TEXT =
  /^<<<UNTRUSTED_ARTIFACT_CONTENT (\w+)>>>\n([\s\S]*)\n<<<END_UNTRUSTED_ARTIFACT_CONTENT \1>>>$/

export const withoutFence = (text: string): string => FENCED_TEXT.exec(text)?.[2] ?? text

export const factClaimsViewOf = (result: JsonValue | undefined): FactClaimsView | null => {
  if (result === undefined || result === null) return null
  const value = unwrapped(result)
  if (!isRecord(value) || !Array.isArray(value.claims)) return null
  return {
    revealed: Boolean(value.revealed),
    claims: value.claims.filter(isRecord).map((claim) => {
      const document = isRecord(claim.document) ? claim.document : {}
      const name =
        typeof document.name === 'string' && document.name ? withoutFence(document.name) : ''
      const fileId = typeof claim.corpus_file_id === 'string' ? claim.corpus_file_id : ''
      const url = typeof document.source_url === 'string' ? document.source_url : ''
      return {
        quote: typeof claim.quote === 'string' ? withoutFence(claim.quote) : '',
        document: name || fileId || 'document',
        sourceUrl: /^https?:\/\//.test(url) ? url : '',
      }
    }),
  }
}
