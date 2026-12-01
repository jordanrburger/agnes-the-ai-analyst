import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AdoptionKpis = components['schemas']['AdoptionKpisResponse']
export type AdoptionWindow = AdoptionKpis['window']
export type AdoptionDay = components['schemas']['AdoptionDay']
export type AdoptionSkillRow = components['schemas']['AdoptionTopSkillRow']
export type AdoptionUserRow = components['schemas']['AdoptionTopUserRow']
export type AdoptionHome = components['schemas']['AdoptionHomeResponse']
export type AdoptionHomeKind = components['schemas']['AdoptionHomeKind']
export type AdoptionHomePerson = components['schemas']['AdoptionHomePerson']

export const ADOPTION_WINDOWS: AdoptionWindow[] = ['24h', '7d', '30d']

export function adoptionApi(api: ApiClient) {
  return {
    kpis: (window: AdoptionWindow): Promise<AdoptionKpis> =>
      unwrap(api.GET('/api/admin/adoption/kpis', { params: { query: { window } } })),
    home: (window: AdoptionWindow, q = ''): Promise<AdoptionHome> =>
      unwrap(
        api.GET('/api/admin/adoption/home', {
          params: { query: q ? { window, q } : { window } },
        }),
      ),
    series: (): Promise<AdoptionDay[]> =>
      unwrap(api.GET('/api/admin/adoption/series')).then((response) => response.days),
    topSkills: (window: AdoptionWindow): Promise<AdoptionSkillRow[]> =>
      unwrap(api.GET('/api/admin/adoption/top-skills', { params: { query: { window } } })).then(
        (response) => response.rows,
      ),
    topUsers: (window: AdoptionWindow, q: string): Promise<AdoptionUserRow[]> =>
      unwrap(
        api.GET('/api/admin/adoption/top-users', {
          params: { query: { window, q: q || undefined, limit: 10 } },
        }),
      ).then((response) => response.rows),
  }
}
