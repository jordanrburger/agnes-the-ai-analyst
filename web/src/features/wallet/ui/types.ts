export interface PersonRef {
  id: string
  name: string | null
  email: string | null
  deleted: boolean
}

export interface AgentRef {
  id: string
  name: string | null
  deleted: boolean
}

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
