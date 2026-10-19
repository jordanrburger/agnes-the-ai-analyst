import type { components } from '../../api/schema'

export type AdminAgentsInventory = components['schemas']['AdminAgentsInventory']
export type AdminAgentRow = components['schemas']['AdminAgentRow']
export type AdminAgentTokensRevoked = components['schemas']['AdminAgentTokensRevoked']
export type AdminAgentTransferred = components['schemas']['AdminAgentTransferred']
export type AdminAgentPendingShare = components['schemas']['AdminAgentPendingShare']
export type AdminAgentShare = components['schemas']['AdminAgentShare']
export type AgentShareHistory = components['schemas']['AgentShareHistory']
export type AgentShareEvent = components['schemas']['AgentShareEvent']
export type ShareDecision = 'approve' | 'reject'
export type SharePreview = components['schemas']['SharePreview']
export type SharePreviewItem = components['schemas']['SharePreviewItem']
export type GroupMember = components['schemas']['MemberResponse']
