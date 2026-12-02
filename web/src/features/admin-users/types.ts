import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type AdminUser = Schemas['UserResponse']
export type GroupBrief = Schemas['GroupBrief']
export type AdminGroup = Schemas['GroupResponse']
export type UsersSummary = Schemas['UsersSummaryResponse']
export type ResetPasswordResult = Schemas['ResetPasswordResponse']
export type ServiceAccount = Schemas['ServiceAccountResponse']
export type CreatedToken = Schemas['CreateTokenResponse']
export type ArtifactAudience = Schemas['ArtifactAudienceResponse']

export type TokenKind = 'general' | 'telemetry' | 'sharepoint_sites' | 'directory_import'

export interface UsersFilter {
  search: string
  group_id: string
}

export interface LinkResult {
  title: string
  email: string
  url: string
  emailSent: boolean
  kind: 'reset' | 'invite'
}
