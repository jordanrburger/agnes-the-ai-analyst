import type { components } from '../../api/schema'

export type DigestPreview = components['schemas']['KnowledgeDigestPreview']
export type DigestDetail = components['schemas']['KnowledgeDigestDetail']
export type CreateDigestRequest = components['schemas']['CreateKnowledgeDigestRequest']
export type UpdateDigestRequest = components['schemas']['UpdateKnowledgeDigestRequest']

export interface Collection {
  id: string
  name?: string | null
  slug?: string | null
}

export interface DigestFormValues {
  title: string
  slug: string
  instructions: string
  source_corpus_ids: string[]
}
