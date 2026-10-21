import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type ProposalSummary = Schemas['MemoryProposalSummaryOut']
export type Proposal = Schemas['MemoryProposalOut']
export type ProposalPage = Schemas['MemoryProposalListResponse']
export type Evidence = Schemas['MemoryEvidenceOut']
export type DecisionBody = Schemas['MemoryProposalDecisionIn']
export type Decision = Schemas['MemoryDecisionOut']
export type StatementEditBody = Schemas['MemoryStatementEditIn']
export type StatementEdit = Schemas['MemoryStatementEditOut']
export type RetargetBody = Schemas['MemoryRetargetIn']
export type PromoteBody = Schemas['MemorySourceGapPromotionIn']
export type Item = Schemas['MemoryItemOut']
export type ItemDetail = Schemas['MemoryItemDetailOut']
export type Revision = Schemas['MemoryRevisionOut']
export type Usage = Schemas['MemoryItemUsageOut']
export type UsageResponse = Schemas['MemoryItemUsageResponse']
export type Check = Schemas['MemoryCheckOut']
export type CheckDetail = Schemas['MemoryCheckDetailOut']
export type OpenQuestion = Schemas['OpenQuestionOut']
export type OpenQuestionSample = Schemas['OpenQuestionSampleOut']
export type OpenQuestionWording = Schemas['OpenQuestionWordingOut']
export type Domain = Schemas['MemoryDomainOut']
export type ShareTarget = Schemas['ShareTargetResponse']
export type Pipeline = Schemas['PipelineOut']
export type CaptureHealth = Schemas['CaptureHealthOut']
export type UnbackedProposal = Schemas['UnbackedProposalOut']
export type Stage = Schemas['StageOut']
export type CostRow = Schemas['CostRowOut']
export type JudgementRow = Schemas['JudgementRowOut']
export type Impact = Schemas['ImpactOut']
export type NodeImpact = Schemas['NodeImpactOut']
export type CorpusImpact = Schemas['CorpusImpactOut']
export type NodeLevel = 'theme' | 'category' | 'topic'
export type LevelImpact = NodeImpact & { level: NodeLevel }
export type TopicFinding = Schemas['TopicFinding']
export type TopicFindings = Schemas['TopicFindings']
export type ProposalTopicFinding = Schemas['MemoryProposalTopicFindingOut']
export type SkillProposal = Schemas['SkillProposalOut']

export type ProposalStatus = NonNullable<ProposalListParams['status']>
export type ProposalAction = NonNullable<ProposalListParams['action']>

export interface ProposalListParams {
  status?: 'open' | 'drafted' | 'evaluating' | 'unverified' | 'verified' | 'rejected' | 'applied'
  target_kind?: 'memory' | 'semantic_model' | 'source_gap' | 'skill'
  action?: 'create' | 'update' | 'retire' | 'resolve_conflict'
  limit?: number
  cursor?: string
  q?: string
}

export interface ItemListParams {
  status?: 'active' | 'retired'
  domain_id?: string
  limit?: number
}

export interface CheckListParams {
  proposal_id?: string
  item_id?: string
}
