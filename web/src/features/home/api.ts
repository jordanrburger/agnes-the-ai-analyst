import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type HomePage = components['schemas']['HomePage']
export type HomeAgent = components['schemas']['HomeAgent']
export type HomeStats = components['schemas']['HomeStatsResponse']
export type StatsWindow = HomeStats['window']
export type SetupCode = components['schemas']['SetupCodeResponse']
export type OnboardedSource = components['schemas']['OnboardedRequest']['source']
export type MacosAppRelease = components['schemas']['MacosAppRelease']
export type MacosAppVariant = components['schemas']['MacosAppVariant']

export function homeApi(api: ApiClient) {
  return {
    page: (): Promise<HomePage> => unwrap(api.GET('/api/home')),
    stats: (window: StatsWindow): Promise<HomeStats> =>
      unwrap(api.GET('/api/me/home-stats', { params: { query: { window } } })),
    setOnboarded: (onboarded: boolean, source: OnboardedSource) =>
      unwrap(api.POST('/api/me/onboarded', { body: { onboarded, source } })),
    onboardingStatus: () => unwrap(api.GET('/api/me/onboarding-status')),
    markUseAnywhere: () => unwrap(api.POST('/api/me/journey/use-anywhere')),
    macosApp: (): Promise<MacosAppRelease> => unwrap(api.GET('/api/desktop/macos/latest')),
    setupCode: (): Promise<SetupCode> => unwrap(api.POST('/api/me/setup-code')),
    mintLoginToken: (name: string): Promise<string> =>
      unwrap(
        api.POST('/auth/tokens', {
          body: { name, expires_in_days: 90, scope: 'general', surface: 'all' },
        }),
      ).then((res) => res.token),
  }
}

export type HomeApi = ReturnType<typeof homeApi>
