import type { components, operations } from '../../api/schema'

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
export type MergeBody = Schemas['MemoryProposalMergeIn']
export type MergeResult = Schemas['MemoryProposalMergeOut']
export type PromoteBody = Schemas['MemorySourceGapPromotionIn']
export type ReachPreview = Schemas['MemoryReachPreviewOut']
export type Item = Schemas['MemoryItemOut']
export type ItemPage = Schemas['MemoryItemListResponse']
export type ItemDetail = Schemas['MemoryItemDetailOut']
export type ItemOpenProposal = Schemas['MemoryItemOpenProposalOut']
export type Revision = Schemas['MemoryRevisionOut']
export type Usage = Schemas['MemoryItemUsageOut']
export type UsageResponse = Schemas['MemoryItemUsageResponse']
export type Check = Schemas['MemoryCheckOut']
export type CheckDetail = Schemas['MemoryCheckDetailOut']
export type Verification = Schemas['MemoryVerificationOut']
export type WorseCheck = Schemas['MemoryWorseCheckOut']
export type OpenQuestion = Schemas['OpenQuestionOut']
export type OpenQuestionSample = Schemas['OpenQuestionSampleOut']
export type OpenQuestionWording = Schemas['OpenQuestionWordingOut']
export type OpenQuestionDetail = Schemas['OpenQuestionDetailOut']
export type OpenQuestionAskers = Schemas['OpenQuestionAskersOut']
export type QuestionDraft = Schemas['OpenQuestionDraftOut']
export type QuestionResolutionBody = Schemas['OpenQuestionResolutionIn']
export type QuestionResolution = Schemas['OpenQuestionResolutionOut']
export type QuestionTarget = QuestionResolutionBody['target']
export type Improvements = Schemas['ImprovementsOut']
export type SourceGap = Schemas['SourceGapOut']
export type SourceGapStatus = SourceGap['status']
export type SourceGapPage = Schemas['SourceGapListResponse']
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

export type ProposalListParams = NonNullable<
  operations['list_memory_proposals_api_memory_proposals_get']['parameters']['query']
>
export type ProposalStatus = NonNullable<ProposalListParams['status']>
export type ProposalAction = NonNullable<ProposalListParams['action']>[number]
export type ProposalCheck = NonNullable<ProposalListParams['check']>[number]

export type ItemListParams = NonNullable<
  operations['list_memory_items_api_memory_items_get']['parameters']['query']
>
export type ItemVerification = NonNullable<ItemListParams['verification']>[number]

export interface CheckListParams {
  proposal_id?: string
  item_id?: string
}
