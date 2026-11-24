import type { JsonValue } from '../../api/chatFrames'
import type { components } from '../../api/schema'
import type { ChatAbout } from '../../patterns/askHandoff'
import type { SteeringOutcome } from './steering'

export type HistoryMessage = components['schemas']['ChatMessage']
export type ReissuedTicket = components['schemas']['ReissuedTicket']
export type CreatedSession = components['schemas']['CreatedSession']
export type AgentQuestion = components['schemas']['AgentQuestionCard']
export type AgentHandoff = components['schemas']['AgentHandoffCard']
export type ConversationArtifact = components['schemas']['ConversationArtifact']
export type MessageSources = components['schemas']['MessageSources']
export type SourceClaim = components['schemas']['SourceClaim']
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
}

export interface QuestionCard {
  kind: 'question'
  requestId: string
  questions: QuestionSpec[]
  decision: QuestionDecision | null
  answers: Record<string, string>
  sending: boolean
}

export type DecisionCard = ApprovalCard | QuestionCard

export type DeliveryStatus = 'sending' | 'failed'

export interface ChatMessage {
  id: string
  persistedId?: string
  role: 'user' | 'assistant'
  parts: MessagePart[]
  createdAt?: string
  senderEmail?: string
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
  agentQuestion?: AgentQuestion
  agentHandoff?: AgentHandoff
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
  resendId?: string
  pluginsCheck?: { withoutPlugins: boolean }
  askAgainId?: string
  action?: { label: string; run: () => void }
}

export type TranscriptItem =
  | { kind: 'message'; message: ChatMessage }
  | { kind: 'notice'; notice: ChatNotice }
  | { kind: 'cleared'; cleared: ContextCleared }

export interface ContextCleared {
  id: string
  createdAt?: string
  clientMsgId?: string
}

export type ActivityKind = 'starting' | 'thinking' | 'compacting' | 'tool_input'

export interface Activity {
  kind: ActivityKind
  tool: string | null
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
  liveStanding: readonly LiveStanding[]
  artifacts: readonly ConversationArtifact[]
  companionClosed: string | null
  restartInterruptedTurn: boolean
  computerStarting?: boolean
}

export const emptyTranscript: TranscriptState = {
  items: [],
  turnInFlight: false,
  activity: null,
  title: null,
  readOnly: false,
  decisions: {},
  liveStanding: [],
  artifacts: [],
  companionClosed: null,
  restartInterruptedTurn: false,
}
