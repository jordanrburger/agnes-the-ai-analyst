import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { GrantTier } from '../../patterns'

export type AccessOverview = components['schemas']['AccessOverviewResponse']
export type OverviewGroup = components['schemas']['AccessOverviewGroup']
export type OverviewGrant = components['schemas']['AccessOverviewGrant']
export type OverviewResource = components['schemas']['AccessOverviewResource']
export type GrantBatchItem = components['schemas']['GrantBatchItem']

export type UnitGroupPreview = components['schemas']['UnitGroupPreview']
export type UnitGroupCreated = components['schemas']['UnitGroupCreated']
export type UnitGroupRepointed = components['schemas']['UnitGroupRepointed']

export interface UnitFields {
  unit_path?: string[] | null
  include_below?: boolean | null
}

export interface UnitChoice {
  path: string[]
  includeBelow: boolean
}

export type GroupMember = components['schemas']['MemberResponse']
export type SuperAdmins = components['schemas']['SuperAdminsResponse']
export type SuperAdmin = components['schemas']['SuperAdminResponse']
export type UsersSummary = components['schemas']['UsersSummaryResponse']

export const OVERVIEW_KEY = ['admin-access-overview'] as const
export const GROUP_UNITS_KEY = ['admin-access-group-units'] as const
export const MEMBERS_KEY = ['admin-access-members'] as const
export const SUPER_ADMINS_KEY = ['admin-access-super-admins'] as const

export function readableBatchRefusal(error: unknown): unknown {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== 'object')
    return error
  const detail = error.detail as { error?: unknown; message?: unknown; items?: unknown }
  if (detail.error !== 'grant_batch_refused' || !Array.isArray(detail.items)) return error
  const sentences = [
    ...new Set(
      detail.items
        .map((item) =>
          item && typeof item === 'object' ? (item as { message?: unknown }).message : null,
        )
        .filter(
          (message): message is string => typeof message === 'string' && message.includes(' '),
        ),
    ),
  ]
  const message = sentences.length
    ? sentences.join(' ')
    : typeof detail.message === 'string'
      ? detail.message
      : error.message
  return new ApiError(
    message,
    error.status,
    error.fieldErrors,
    error.detail,
    error.body,
    error.code,
  )
}

function confirmQuery(confirmOwned: boolean) {
  return confirmOwned ? { confirm_owned: true } : undefined
}
const OWNER_LOOKUP_CAP = 50

export function accessApi(api: ApiClient) {
  return {
    overview: (): Promise<AccessOverview> => unwrap(api.GET('/api/admin/access-overview')),
    peopleNames: async (owners: readonly string[]): Promise<Map<string, string>> => {
      const names = new Map<string, string>()
      const remember = (users: { email: string; name?: string | null }[]) => {
        for (const u of users) if (u.email && u.name) names.set(u.email.toLowerCase(), u.name)
      }
      if (owners.length === 0) return names
      remember(await unwrap(api.GET('/api/users', { params: { query: { limit: 1000 } } })))
      const missing = owners.filter((o) => !names.has(o)).slice(0, OWNER_LOOKUP_CAP)
      const found = await Promise.allSettled(
        missing.map((email) =>
          unwrap(api.GET('/api/users', { params: { query: { search: email, limit: 5 } } })),
        ),
      )
      for (const result of found) if (result.status === 'fulfilled') remember(result.value)
      return names
    },
    changeTier: (grant_id: string, requirement: GrantTier) =>
      unwrap(
        api.PUT('/api/admin/grants/{grant_id}', {
          params: { path: { grant_id } },
          body: { requirement },
        }),
      ),
    revoke: (grant_id: string) =>
      unwrap(api.DELETE('/api/admin/grants/{grant_id}', { params: { path: { grant_id } } })),
    batch: (items: GrantBatchItem[]) =>
      unwrap(api.POST('/api/admin/grants:batch', { body: { items } })).catch((error: unknown) => {
        throw readableBatchRefusal(error)
      }),
    createGroup: (name: string, description: string, owned = false) =>
      unwrap(
        api.POST('/api/admin/groups', {
          body: { name, description: description || null, owned },
        }),
      ),
    updateGroup: (
      group_id: string,
      body: { name?: string; description?: string },
      confirmOwned = false,
    ) =>
      unwrap(
        api.PATCH('/api/admin/groups/{group_id}', {
          params: { path: { group_id }, query: confirmQuery(confirmOwned) },
          body,
        }),
      ),
    deleteGroup: (group_id: string, confirmOwned = false) =>
      unwrap(
        api.DELETE('/api/admin/groups/{group_id}', {
          params: { path: { group_id }, query: confirmQuery(confirmOwned) },
        }),
      ),
    groupUnits: async (): Promise<Map<string, UnitChoice>> => {
      const groups = await unwrap(api.GET('/api/admin/groups'))
      return new Map(
        groups.flatMap((group) =>
          group.unit_path && group.unit_path.length > 0
            ? [
                [
                  group.id,
                  { path: group.unit_path, includeBelow: group.include_below !== false },
                ] as const,
              ]
            : [],
        ),
      )
    },
    previewUnitGroup: (choice: UnitChoice): Promise<UnitGroupPreview> =>
      unwrap(
        api.POST('/api/admin/unit-groups/preview', {
          body: { unit_path: choice.path, include_below: choice.includeBelow },
        }),
      ),
    createUnitGroup: (name: string, description: string, choice: UnitChoice) =>
      unwrap(
        api.POST('/api/admin/unit-groups', {
          body: {
            name,
            description: description || null,
            unit_path: choice.path,
            include_below: choice.includeBelow,
          },
        }),
      ),
    repointUnitGroup: (group_id: string, choice: UnitChoice, dry_run: boolean) =>
      unwrap(
        api.PATCH('/api/admin/unit-groups/{group_id}', {
          params: { path: { group_id } },
          body: { unit_path: choice.path, include_below: choice.includeBelow, dry_run },
        }),
      ),
    members: (group_id: string): Promise<GroupMember[]> =>
      unwrap(api.GET('/api/admin/groups/{group_id}/members', { params: { path: { group_id } } })),
    addMember: (group_id: string, email: string, confirmOwned = false) =>
      unwrap(
        api.POST('/api/admin/groups/{group_id}/members', {
          params: { path: { group_id }, query: confirmQuery(confirmOwned) },
          body: { email },
        }),
      ),
    removeMember: (group_id: string, user_id: string, confirmOwned = false) =>
      unwrap(
        api.DELETE('/api/admin/groups/{group_id}/members/{user_id}', {
          params: { path: { group_id, user_id }, query: confirmQuery(confirmOwned) },
        }),
      ),
    superAdmins: (): Promise<SuperAdmins> => unwrap(api.GET('/api/admin/super-admins')),
    addSuperAdmin: (email: string) =>
      unwrap(api.POST('/api/admin/super-admins', { body: { email } })),
    removeSuperAdmin: (user_id: string) =>
      unwrap(api.DELETE('/api/admin/super-admins/{user_id}', { params: { path: { user_id } } })),
    invite: (email: string, confirmOutsideDomain = false) =>
      api.POST('/api/users', {
        body: {
          email,
          name: email.split('@')[0] ?? email,
          send_invite: true,
          confirm_outside_domain: confirmOutsideDomain,
        },
      }),
    people: async (search: string) =>
      (
        await unwrap(
          api.GET('/api/users', { params: { query: { search, limit: 20, active: true } } }),
        )
      ).map((person) => ({ id: person.id, email: person.email, name: person.name })),
    summary: (): Promise<UsersSummary> => unwrap(api.GET('/api/users/summary')),
    groupsWithMember: async (q: string): Promise<{ ids: Set<string>; people: number }> => {
      const found = (await unwrap(
        api.GET('/api/admin/groups/member-search', { params: { query: { q } } }),
      )) as { matches?: { group_id?: string }[]; matched_people?: number }
      return {
        ids: new Set((found.matches ?? []).map((m) => String(m.group_id ?? ''))),
        people: found.matched_people ?? 0,
      }
    },
    searchResources: async (resource_type: string, q: string) =>
      (await unwrap(
        api.GET('/api/admin/access/resources/{resource_type}/search', {
          params: { path: { resource_type }, query: { q, limit: 50 } },
        }),
      )) as Record<string, unknown>[],
  }
}

export type AccessApi = ReturnType<typeof accessApi>
