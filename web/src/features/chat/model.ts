import type { JsonValue } from '../../api/chatFrames'
import type { components } from '../../api/schema'

export type HistoryMessage = components['schemas']['ChatMessage']
export type ReissuedTicket = components['schemas']['ReissuedTicket']
export type CreatedSession = components['schemas']['CreatedSession']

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
  startedAt?: number
  endedAt?: number
}

export type MessagePart = TextPart | ToolPart

export type DeliveryStatus = 'sending' | 'failed'

export interface ChatMessage {
  id: string
  persistedId?: string
  role: 'user' | 'assistant'
  parts: MessagePart[]
  createdAt?: string
  senderEmail?: string
  clientMsgId?: string
  turnId?: string
  status?: DeliveryStatus
  streaming?: boolean
}

export interface ChatNotice {
  id: string
  tone: NoticeTone
  text: string
  details?: string
  resumable?: boolean
  action?: { label: string; run: () => void }
}

export type TranscriptItem =
  { kind: 'message'; message: ChatMessage } | { kind: 'notice'; notice: ChatNotice }

export type ActivityKind = 'starting' | 'thinking' | 'compacting' | 'tool_input'

export interface Activity {
  kind: ActivityKind
  tool: string | null
}

export interface TranscriptState {
  items: TranscriptItem[]
  turnInFlight: boolean
  activity: Activity | null
  title: string | null
  readOnly: boolean
}

export const emptyTranscript: TranscriptState = {
  items: [],
  turnInFlight: false,
  activity: null,
  title: null,
  readOnly: false,
}
