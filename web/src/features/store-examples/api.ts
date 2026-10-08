import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type GuardrailThresholds = components['schemas']['GuardrailThresholds']

export function storeExamplesApi(api: ApiClient) {
  return {
    guardrails: (): Promise<GuardrailThresholds> => unwrap(api.GET('/api/store/guardrails')),
  }
}
