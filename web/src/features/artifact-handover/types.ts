import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type OwnerRow = Schemas['DeactivatedOwnerOut']
export type OwnedBy = Schemas['OwnedByResponse']
export type OwnedArtifact = Schemas['OwnedArtifactOut']
export type ReassignResponse = Schemas['ReassignResponse']
export type ReassignResult = Schemas['ReassignResultOut']

export interface HandoverPerson {
  id: string
  email?: string | null
  name?: string | null
}

export interface ReassignRequest {
  from: string
  to: string
  ids: string[] | null
}

export interface ReassignRun {
  moved: number
  alreadyOwned: number
  skipped: number
  failed: number
  remaining: number | null
  results: ReassignResult[]
  unresolved: string[]
  error?: string
}
