import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type TelemetryHealth = components['schemas']['TelemetryHealthResponse']
export type HealthPoint = components['schemas']['HealthPoint']
export type RejectedToken = components['schemas']['RejectedToken']
export type UnassignedIdentity = components['schemas']['UnassignedIdentity']
export type SuggestedAccount = components['schemas']['SuggestedAccount']
export type AssignedIdentity = components['schemas']['AssignedIdentityResponse']
export type RequiredPerson = components['schemas']['RequiredPerson']

export const HEALTH_WINDOWS = ['1h', '24h', '7d', '30d'] as const
export type HealthWindow = (typeof HEALTH_WINDOWS)[number]
export const DEFAULT_HEALTH_WINDOW: HealthWindow = '24h'

export function telemetryHealthApi(api: ApiClient) {
  return {
    report: (window: HealthWindow): Promise<TelemetryHealth> =>
      unwrap(api.GET('/api/admin/telemetry/health', { params: { query: { window } } })),
    assign: (identityId: string, user: string): Promise<AssignedIdentity> =>
      unwrap(
        api.PUT('/api/admin/telemetry/identities/{identity_id}', {
          params: { path: { identity_id: identityId } },
          body: { user },
        }),
      ),
  }
}
