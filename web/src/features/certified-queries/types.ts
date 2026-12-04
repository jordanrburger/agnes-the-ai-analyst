import type { components } from '../../api/schema'

export type CertifiedQuery = components['schemas']['CertifiedQuerySummary']
export type CertifiedQueryDetail = components['schemas']['CertifiedQueryDetail']
export type CertifiedQueryList = components['schemas']['CertifiedQueryList']

export type OwnerFacet = 'all' | 'mine'
export type StateFacet = 'all' | 'certified' | 'stale' | 'uncertified'

export interface QuerySearch {
  q?: string
  owner?: Exclude<OwnerFacet, 'all'>
  state?: Exclude<StateFacet, 'all'>
}

export type ExpectedResult = {
  columns: string[]
  rows: unknown[][]
}

export type Tolerance = {
  abs?: number
  rel?: number
}

export interface CertifyPayload {
  referenceParams: Record<string, unknown>
  expectedResult: ExpectedResult
  tolerance: Tolerance
  expectedDefinitionHash: string
}

export interface ParamDeclaration {
  name: string
  type: string
  required?: boolean
  default?: unknown
  allowed?: unknown[] | null
  min?: unknown
  max?: unknown
  format?: string | null
}
