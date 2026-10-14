import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { AdoptionWindow } from '../admin-adoption/api'

export type AdoptionUserKpis = components['schemas']['AdoptionUserKpisResponse']
export type AdoptionUserDay = components['schemas']['AdoptionUserDay']
export type AdoptionUserSkillRow = components['schemas']['AdoptionUserSkillRow']
export type AdoptionUserToolRow = components['schemas']['AdoptionUserToolRow']
export type AdoptionTargetUser = components['schemas']['UserResponse']

export interface AdoptionUserDetail {
  user: AdoptionTargetUser
  kpis: AdoptionUserKpis
}

export function adoptionUserApi(api: ApiClient, user_id: string) {
  const path = { user_id }
  return {
    detail: async (window: AdoptionWindow): Promise<AdoptionUserDetail> => {
      const [user, kpis] = await Promise.all([
        unwrap(api.GET('/api/users/{user_id}', { params: { path } })),
        unwrap(
          api.GET('/api/admin/adoption/users/{user_id}/kpis', {
            params: { path, query: { window } },
          }),
        ),
      ])
      return { user, kpis }
    },
    series: (): Promise<AdoptionUserDay[]> =>
      unwrap(api.GET('/api/admin/adoption/users/{user_id}/series', { params: { path } })).then(
        (response) => response.days,
      ),
    topSkills: (window: AdoptionWindow): Promise<AdoptionUserSkillRow[]> =>
      unwrap(
        api.GET('/api/admin/adoption/users/{user_id}/top-skills', {
          params: { path, query: { window } },
        }),
      ).then((response) => response.rows),
    topTools: (window: AdoptionWindow): Promise<AdoptionUserToolRow[]> =>
      unwrap(
        api.GET('/api/admin/adoption/users/{user_id}/top-tools', {
          params: { path, query: { window } },
        }),
      ).then((response) => response.rows),
  }
}
