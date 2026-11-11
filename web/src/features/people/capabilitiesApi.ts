import { call, PEOPLE_KEY } from './api'
import type {
  CapabilityEvidenceAsk,
  CapabilityEvidenceDecision,
  CapabilityIn,
  CapabilityList,
  CapabilityOut,
  CapabilityUpdate,
} from './model'

export interface CapabilityHolderQuery {
  person?: string
  agentId?: string
}

export const CAPABILITIES_KEY = [...PEOPLE_KEY, 'capabilities'] as const
export const myCapabilitiesKey = [...CAPABILITIES_KEY, 'mine'] as const
export const capabilityEvidenceKey = (key: string) =>
  [...CAPABILITIES_KEY, 'evidence', key] as const
export const holderCapabilitiesKey = (holder: CapabilityHolderQuery) =>
  [...CAPABILITIES_KEY, 'holder', holder] as const

const MINE_PATH = '/api/directory/me/capabilities'
const evidencePath = (key: string) => `/api/v1/capability-evidence/${encodeURIComponent(key)}`
const capabilityPath = (id: string) => `${MINE_PATH}/${encodeURIComponent(id)}`

function holderPath(holder: CapabilityHolderQuery): string {
  const params = new URLSearchParams()
  if (holder.person) params.set('person', holder.person)
  if (holder.agentId) params.set('agent_id', holder.agentId)
  params.set('limit', '200')
  return `/api/directory/capabilities?${params.toString()}`
}

export const capabilitiesApi = {
  mine: (): Promise<CapabilityList> => call('GET', MINE_PATH),
  ofHolder: (holder: CapabilityHolderQuery): Promise<CapabilityList> =>
    call('GET', holderPath(holder)),
  declare: (body: CapabilityIn): Promise<CapabilityOut> => call('POST', MINE_PATH, body),
  update: (id: string, body: CapabilityUpdate): Promise<CapabilityOut> =>
    call('PUT', capabilityPath(id), body),
  retire: (id: string): Promise<CapabilityOut> => call('DELETE', capabilityPath(id)),
  evidence: (key: string): Promise<CapabilityEvidenceAsk> => call('GET', evidencePath(key)),
  confirm: (key: string, body: CapabilityEvidenceDecision): Promise<CapabilityEvidenceAsk> =>
    call('POST', `${evidencePath(key)}/confirm`, body),
  decline: (key: string): Promise<CapabilityEvidenceAsk> =>
    call('POST', `${evidencePath(key)}/decline`),
}
