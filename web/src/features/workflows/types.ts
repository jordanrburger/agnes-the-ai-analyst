import type { components } from '../../api/schema'

export type WorkflowListItem = components['schemas']['WorkflowListItem']
export type WorkflowShow = components['schemas']['WorkflowShow']
export type WorkflowRestored = components['schemas']['WorkflowRestored']
export type WorkflowSaved = components['schemas']['WorkflowSaved']
export type WorkflowValidation = components['schemas']['ValidationOut']
export type WorkflowVersion = components['schemas']['WorkflowVersionOut']
export type WorkflowReadiness = components['schemas']['WorkflowReadinessOut']
export type WorkflowCheck = components['schemas']['WorkflowCheckOut']
export type WorkflowActivation = components['schemas']['WorkflowActivationOut']
export type WorkflowConsent = components['schemas']['WorkflowConsentOut']
export type WorkflowConsentRequest = components['schemas']['WorkflowConsentRequestOut']
export type WorkflowConsentAsk = components['schemas']['WorkflowConsentAskOut']
export type WorkflowAskLenders = components['schemas']['WorkflowAskLendersOut']
export type WorkflowDeputy = components['schemas']['WorkflowDeputyOut']
export type WorkflowDeputies = components['schemas']['WorkflowDeputiesOut']
export type EventWebhook = components['schemas']['EventWebhookOut']
export type EventWebhookSecret = components['schemas']['EventWebhookSecretOut']
export type WebhookTrigger = components['schemas']['WebhookTriggerOut']
export type WebhookTriggerSecret = components['schemas']['WebhookTriggerSecretOut']
export type WebhookTriggerArm = components['schemas']['WebhookTriggerPut']
export type WebhookProvider = WebhookTriggerArm['provider']
export type WorkflowForm = components['schemas']['FormOut']
export type FormReceipt = components['schemas']['FormReceipt']
export type FormSubmitted = components['schemas']['FormSubmitOut']
export type WorkflowPause = components['schemas']['WorkflowPauseOut']
export type WorkflowHandover = components['schemas']['WorkflowHandoverOut']
export type WorkflowTemplate = components['schemas']['WorkflowTemplateOut']
export type WorkflowTemplateList = components['schemas']['WorkflowTemplateListOut']
export type WorkflowTemplateDetail = components['schemas']['WorkflowTemplateDetailOut']
export type RecipientsPreview = components['schemas']['RecipientsPreviewOut']
export type WorkflowJobGrant = components['schemas']['WorkflowJobGrantShown']
export type WorkflowJobGranted = components['schemas']['WorkflowJobGrantOut']
export type DataAppRow = components['schemas']['DataAppOut']
export type AppJob = components['schemas']['DataAppJobOut']

export type WorkflowRun = components['schemas']['RunConsoleOut']
export type ActivationImpact = components['schemas']['ActivationImpactOut']
export type RunsSummary = components['schemas']['RunsSummaryOut']
export type WorkflowRunDetail = components['schemas']['RunDetailConsoleOut']
export type RunConsole = components['schemas']['RunConsoleDetailOut']
export type AgentRunRef = components['schemas']['AgentRunRefOut']
export type JobRunRef = components['schemas']['JobRunRefOut']
export type RunCost = components['schemas']['RunCostOut']
export type RunActivity = components['schemas']['ActivityOut']
export type NextSchedule = components['schemas']['RunNextScheduleOut']
export type WorkflowRunCancel = components['schemas']['CancelOut']
export type WorkflowRerun = components['schemas']['RerunOut']
export type RerunState = components['schemas']['RerunStateOut']

export interface RunStep {
  id: string
  run_id: string
  step_path: string
  branch: string
  iteration: number
  state: string
  attempts: number
  max_attempts: number
  decision: Record<string, unknown> | null
  output: unknown
  started_at: string | null
  finished_at: string | null
  data_reads?: unknown
  data_limits?: unknown
  waits_for?: StepWait | null
  agent_text_fields?: string[] | null
  answer_schema?: Record<string, unknown> | null
  person_step?: boolean
  agent_run_id?: string | null
}

export interface StepWait {
  kind: 'question' | 'approval'
  who: 'person' | 'owner' | 'agent'
  name: string | null
  you: boolean
  either?: boolean
}

export interface RunAttempt {
  id: string
  attempt_no: number
  state: string
  error: string | null
}

export interface RunReceipt {
  id: string
  state: string
  provider_ref: string | null
}

export interface RunApproval {
  id: string
  stage: number
  policy: string
  state: string
  owner_routed?: boolean
  approver_agent_id?: string | null
  decided_via?: string | null
  decided_at?: string | null
  decision_reason?: string | null
  decision_code?: string | null
  escalated_from?: string | null
  expires_at?: string | null
}

export interface RunInvocation {
  id: string
  run_id: string
  step_run_id: string | null
  contract_name: string
  effect: string
  state: string
  attempts: RunAttempt[]
  receipts: RunReceipt[]
  can_reconcile?: boolean
  approvals?: RunApproval[]
}

export interface RunPaths {
  mode: string
  exercised: string[]
  not_exercised: string[]
  simulated_writes: string[]
  seeded: string[]
  deduped: string[]
}

export type WorkflowReconcileOutcome = 'accepted' | 'not_sent'
export type WorkflowReconcile = components['schemas']['ReconcileOut']

export type WorkflowApproval = components['schemas']['ApprovalItem']
export type FieldOrigin = components['schemas']['FieldOriginOut']
export type OriginSource = components['schemas']['OriginSourceOut']
export type WorkflowApprovalDetail = components['schemas']['ApprovalDetail']
export type ApprovalAnswer = components['schemas']['DecisionBody']['decision']
export type WorkflowApprovalDecision =
  components['schemas']['app__api__workflow_approvals__DecisionOut']

export type WorkflowTask = components['schemas']['WorkflowTaskItem']
export type WorkflowTaskAnswered = components['schemas']['WorkflowTaskAnswerOut']

export type WorkflowDsl = components['schemas']['DslOut']
export type ConnectionToolsView = components['schemas']['ConnectionToolsOut']
export type EditorCatalogue = components['schemas']['WorkflowEditorCatalogue']
export type EditorField = components['schemas']['WorkflowEditorField']
export type EditorKind = components['schemas']['WorkflowEditorKind']
export type EditorPart = components['schemas']['WorkflowEditorPart']
export type EditorKey = components['schemas']['WorkflowEditorKey']
export type EditorIcon = components['schemas']['WorkflowEditorInsertable']['icon']
export type EditorUnavailableAction = components['schemas']['WorkflowEditorUnavailableAction']
export type EditorActionGroup = components['schemas']['WorkflowEditorActionGroup']
export type EditPreviewRequest = components['schemas']['WorkflowEditPreviewIn']
export type EditPreview = components['schemas']['WorkflowEditPreviewOut']
export type EditOp = NonNullable<EditPreviewRequest['ops']>[number]
export type EditOpResult = components['schemas']['WorkflowEditOpResult']
export type EditSlot = components['schemas']['WorkflowEditSlot']
export type EditIssue = components['schemas']['IssueOut']
export type EditStepChange = components['schemas']['WorkflowEditStepChange']

export interface ContractInput {
  name: string
  required: boolean
  type: string
  label: string
  help: string
  control?: EditorField['control'] | null
  binding_kinds?: string[]
}

export interface ContractDestination {
  path: string
  binding_kinds: string[]
  allow_literal: boolean
  required?: boolean
  label: string
  help: string
}

export interface ContractView {
  name: string
  title: string
  provider?: string
  credential_source?: string
  service?: string
  service_icon?: EditorIcon
  description?: string
  effect: string
  via?: string
  inputs: ContractInput[]
  destinations: ContractDestination[]
  requires_person_approval?: boolean
  sender_binding?: string
}

export type Definition = Record<string, unknown>

export interface StepBody {
  title?: string
  [key: string]: unknown
}

export interface DisclosureSource {
  kind: string
  value: string
  label: string
}

export interface DisclosureSharing {
  level: 'private' | 'groups' | 'everyone' | 'public'
  groups: string[]
  people: number | null
}

export interface DisclosurePlace {
  kind: string
  value: string
  title: string | null
  sharing: DisclosureSharing | null
}

export interface Disclosure {
  id: string
  text: string
  destination: DisclosurePlace | null
  sources: DisclosureSource[]
}

export interface Viewer {
  id: string | null
  email: string | null
  isAdmin: boolean
}

export type WorkflowStateKind = 'draft' | 'active' | 'paused'

export type BuiltInJobs = components['schemas']['SchedulerJobsOut']
export type BuiltInJob = components['schemas']['SchedulerJobRow']
