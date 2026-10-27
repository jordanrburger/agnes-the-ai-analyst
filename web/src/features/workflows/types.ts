import type { components } from '../../api/schema'

export type WorkflowListItem = components['schemas']['WorkflowListItem']
export type WorkflowShow = components['schemas']['WorkflowShow']
export type WorkflowVersion = components['schemas']['WorkflowVersionOut']
export type WorkflowReadiness = components['schemas']['WorkflowReadinessOut']
export type WorkflowCheck = components['schemas']['WorkflowCheckOut']
export type WorkflowActivation = components['schemas']['WorkflowActivationOut']
export type WorkflowConsent = components['schemas']['WorkflowConsentOut']
export type WorkflowDeputy = components['schemas']['WorkflowDeputyOut']
export type WorkflowDeputies = components['schemas']['WorkflowDeputiesOut']
export type WorkflowPause = components['schemas']['WorkflowPauseOut']
export type WorkflowHandover = components['schemas']['WorkflowHandoverOut']

export type Definition = Record<string, unknown>

export interface Disclosure {
  pair_id: string
  text: string
}

export interface Viewer {
  id: string | null
  email: string | null
  isAdmin: boolean
}

export type WorkflowStateKind = 'draft' | 'active' | 'paused'
