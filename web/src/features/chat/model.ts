import type { JsonValue } from '../../api/chatFrames'
import type { components } from '../../api/schema'
import type { ChatAbout } from '../../patterns/askHandoff'
import type { SteeringOutcome } from './steering'

export type HistoryMessage = components['schemas']['ChatMessage']
export type ReissuedTicket = components['schemas']['ReissuedTicket']
export type CreatedSession = components['schemas']['CreatedSession']
export type AgentQuestion = components['schemas']['AgentQuestionCard']
export type ConversationArtifact = components['schemas']['ConversationArtifact']
export type MessageSources = components['schemas']['MessageSources']
export type SourceClaim = components['schemas']['SourceClaim']
export type BrainSource = components['schemas']['BrainSource']
export interface LiveStanding extends StoredStanding {
  messageId: string
}

export interface StoredStanding {
  instructionId: string
  revisionId: string
  action: 'add' | 'update' | 'remove'
  text: string
  undone: boolean
  undoable: boolean
}

export type NoticeTone = 'error' | 'warn' | 'info'

export type ToolState = 'input-available' | 'output-available' | 'output-error'

export interface TextPart {
  type: 'text'
  text: string
}

export interface ToolPart {
  type: 'tool'
  tool: string
  tool_use_id: string
  state: ToolState
  args: Record<string, JsonValue>
  result?: JsonValue
  approval?: ApprovalDecision | 'waiting'
  approvalAction?: string
  startedAt?: number
  endedAt?: number
  stopped?: boolean
}

export interface DecisionPart {
  type: 'decision'
  requestId: string
}

export type MessagePart = TextPart | ToolPart | DecisionPart

export type ApprovalDecision =
  | 'allow'
  | 'allow_session'
  | 'deny'
  | 'timeout'
  | 'cancelled'
  | 'unattended'
  | 'superseded'

export type ApprovalChoice = 'allow' | 'allow_session' | 'deny'

export type QuestionDecision = 'answered' | 'dismissed' | 'timeout' | 'unattended' | 'cancelled'

export interface QuestionChoice {
  label: string
  description?: string
  preview?: string
}

export interface QuestionSpec {
  question: string
  header?: string
  multiSelect: boolean
  options: QuestionChoice[]
}

export interface ApprovalCard {
  kind: 'approval'
  requestId: string
  tool: string
  command: string
  commandCut?: boolean
  plan: string
  preview: JsonValue | undefined
  toolUseId?: string
  decision: ApprovalDecision | null
  sending: boolean
  submitted?: ApprovalChoice
  sessionAllowed?: boolean
  alwaysAsks?: boolean
  durable?: boolean
}

export interface QuestionCard {
  kind: 'question'
  requestId: string
  questions: QuestionSpec[]
  decision: QuestionDecision | null
  answers: Record<string, string>
  sending: boolean
}

export type AdminChangeOutcome = 'approved' | 'executed' | 'failed' | 'declined' | 'expired'

export interface AdminChangeDecisionCard {
  kind: 'admin_change'
  requestId: string
  digest: string
  expiresAt?: string
  summary: string
  category: string
  askReason: string[]
  authority: string
  askedBy: string
  method: string
  path: string
  query: string[][]
  body: string | null
  bodyFields: number
  hiddenFields: number
  bodyTruncated: boolean
  identicalRanAt?: string
  decision: AdminChangeOutcome | null
  resultStatus?: number
  stateReason?: string
  sending: boolean
}

export type DecisionCard = ApprovalCard | QuestionCard | AdminChangeDecisionCard

export interface OutsideSource {
  kind: string
  label: string
  firstSeenAt?: string
}

export interface OutsideContentState {
  tainted: boolean
  sources: OutsideSource[]
}

export type DeliveryStatus = 'sending' | 'failed'

export interface ChatMessage {
  id: string
  persistedId?: string
  role: 'user' | 'assistant'
  parts: MessagePart[]
  createdAt?: string
  senderEmail?: string
  senderAgent?: { id: string; name: string }
  clientMsgId?: string
  producerRunId?: string
  attachedArtifacts?: readonly string[]
  quote?: string
  about?: ChatAbout
  turnId?: string
  stopRequested?: boolean
  stopConfirmed?: boolean
  status?: DeliveryStatus
  waiting?: boolean
  steering?: SteeringOutcome
  streaming?: boolean
  arrivedLive?: boolean
  agentQuestion?: AgentQuestion
  standing?: readonly StoredStanding[]
  files?: readonly components['schemas']['MessageFile'][]
  sources?: MessageSources
}

export interface ChatNotice {
  id: string
  tone: NoticeTone
  text: string
  details?: string
  resumable?: boolean
  retry?: boolean
  reask?: boolean
  resendId?: string
  pluginsCheck?: { withoutPlugins: boolean }
  askAgainId?: string
  action?: { label: string; run: () => void }
  cause?: 'engine' | 'awaiting_import'
}

export type TranscriptItem =
  | { kind: 'message'; message: ChatMessage }
  | { kind: 'notice'; notice: ChatNotice }
  | { kind: 'cleared'; cleared: ContextCleared }
  | { kind: 'continued'; continued: ContinuedFrom }
  | AdminChangeDoneItem

export interface AdminChangeDoneItem {
  kind: 'admin_change_done'
  requestId: string
  summary: string
  status: number | null
  failed: boolean
  turnId?: string
}

export interface ContinuedFrom {
  id: string
  sourceSessionId: string
  sourceMessageId: string
  sourceTitle: string
  at: string
}

export interface ContextCleared {
  id: string
  createdAt?: string
  clientMsgId?: string
  reason?: 'length_limit'
}

export type ActivityKind = 'starting' | 'thinking' | 'compacting' | 'tool_input' | 'reaction'

export interface Activity {
  kind: ActivityKind
  tool: string | null
  emoji?: string | null
}

export interface TranscriptState {
  items: TranscriptItem[]
  turnInFlight: boolean
  activeTurnId?: string
  queuedTurnIds?: readonly string[]
  resolvedAdmissionTurnIds?: readonly string[]
  terminalAdmissionTurnIds?: readonly string[]
  stopProofs?: Readonly<
    Record<string, { stopped: boolean; ended: boolean; verified: boolean; confirmed: boolean }>
  >
  activity: Activity | null
  title: string | null
  readOnly: boolean
  decisions: Readonly<Record<string, DecisionCard>>
  outsideContent: OutsideContentState
  liveStanding: readonly LiveStanding[]
  artifacts: readonly ConversationArtifact[]
  companionClosed: string | null
  restartInterruptedTurn: boolean
  computerStarting?: boolean
  heldRestartNotice?: string
}

export const emptyTranscript: TranscriptState = {
  items: [],
  turnInFlight: false,
  activity: null,
  title: null,
  readOnly: false,
  decisions: {},
  outsideContent: { tainted: false, sources: [] },
  liveStanding: [],
  artifacts: [],
  companionClosed: null,
  restartInterruptedTurn: false,
}
