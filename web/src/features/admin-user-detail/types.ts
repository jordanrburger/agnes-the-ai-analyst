import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type Membership = Schemas['UserMembershipResponse']
export type EffectiveAccess = Schemas['EffectiveAccessResponse']
export type EffectiveAccessItem = Schemas['EffectiveAccessItem']
export type UserShares = Schemas['UserSharesResponse']
export type UserShareItem = Schemas['UserShareItem']
export type UserToken = Schemas['AdminTokenItem']
export type UserSessions = Schemas['UserSessionsResponse']
export type UserSessionRow = Schemas['UserSessionRow']
export type UserActivity = Schemas['UserActivityResponse']
export type UserActivityRow = Schemas['UserActivityRow']
export type TableAccess = Schemas['TableAccessDiagnosis']
export type LibraryPreview = Schemas['LibraryPreviewResponse']
export type LibraryPreviewItem = Schemas['LibraryPreviewItem']
export type DailyBudget = Schemas['UserDailyBudget']

export interface ViaGroup {
  group_id: string
  group_name: string
  kind: string
}
