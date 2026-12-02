import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type ServiceAccountDetail = Schemas['ServiceAccountDetailResponse']
export type AccountGroup = Schemas['ServiceAccountGroup']
export type AccountRight = Schemas['ServiceAccountRight']
export type AccountToken = Schemas['ServiceAccountToken']
export type AccountBoundApp = Schemas['ServiceAccountBoundApp']
export type AccountAppJob = Schemas['ServiceAccountAppJob']
export type AccountChange = Schemas['UpdateServiceAccountRequest']
export type NewServiceAccount = Schemas['CreateServiceAccountRequest']

export interface PolicyTableAllowance {
  table_id: string
  table_name: string
  granted_at: string
}

export const READ_DATA_SCOPE = 'read:data'
export const SHAREPOINT_SITES_SCOPE = 'write:sharepoint-sites'
export const DIRECTORY_IMPORT_SCOPE_PREFIX = 'directory-import:'

export interface SiteRegistrarConnection {
  id: string
  name: string
}

export type MintRequest =
  | { kind: 'telemetry'; name: string }
  | { kind: 'general'; name: string; scopes: string[]; expiresInDays: number | null }
  | { kind: 'sharepoint_sites'; connectionId: string; expiresInDays: number | null }
  | { kind: 'directory_import'; name: string; source: string; expiresInDays: number | null }
