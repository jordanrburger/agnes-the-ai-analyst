import type { components } from '../../../api/schema'

export type PersonRef = components['schemas']['PersonRef']

export type AgentRef = components['schemas']['AgentRef']

export type ExposureScope = 'wallet' | 'user' | 'mandate' | 'merchant'

export interface ExposureView {
  scope: ExposureScope
  id: string | null
  reserved_usd: string
  signed_usd: string
  count: number
  as_of: string
}

export type ControlState = Record<string, unknown>
