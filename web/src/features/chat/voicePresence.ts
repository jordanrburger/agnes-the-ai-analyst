import { isTerminalState, type BrowserCallView } from './voiceCall'
import { endText, VOICE_COPY, type VoicePhase } from './voiceCopy'

export interface PhoneCallView {
  phase: VoicePhase
  channel: 'phone'
  name: string
  callId: string
  connectedAt: number | null
  duration: number | null
  endText: string | null
  muted: false
  transcriptId: string | null
}

export type VoiceView = BrowserCallView | PhoneCallView

export interface PresenceFrame {
  callId: string
  channel: string | null
  state: string | null
  connectedAt: string | null
  endReason: string | null
  agentSlug: string | null
  chatSessionId: string | null
}

export interface CurrentCall {
  call_id: string
  channel: string
  state: string
  agent_name?: string | null
  agent_slug?: string | null
  connected_at?: string | null
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

const str = (value: unknown) => (typeof value === 'string' && value !== '' ? value : null)

export const parsePresenceFrame = (raw: unknown): PresenceFrame | null => {
  if (!isRecord(raw) || raw.type !== 'voice_call') return null
  const callId = str(raw.call_id)
  if (!callId) return null
  return {
    callId,
    channel: str(raw.channel),
    state: str(raw.state),
    connectedAt: str(raw.connected_at),
    endReason: str(raw.end_reason),
    agentSlug: str(raw.agent_slug),
    chatSessionId: str(raw.chat_session_id),
  }
}

export const parseTime = (value: string | null | undefined): number | null => {
  const parsed = value ? Date.parse(value) : Number.NaN
  return Number.isNaN(parsed) ? null : parsed
}

export const phoneViewFrom = (
  call: CurrentCall,
  previous: PhoneCallView | null,
  now: number,
): PhoneCallView => {
  const same = previous !== null && previous.callId === call.call_id
  const phase: VoicePhase = call.state === 'connected' ? 'on_call' : 'ringing'
  const connectedAt = parseTime(call.connected_at) ?? (same ? previous.connectedAt : null)
  return {
    phase,
    channel: 'phone',
    callId: call.call_id,
    name:
      call.agent_name || (same ? previous.name : '') || call.agent_slug || VOICE_COPY.agentFallback,
    connectedAt: phase === 'on_call' ? (connectedAt ?? now) : connectedAt,
    duration: null,
    endText: null,
    muted: false,
    transcriptId: same ? previous.transcriptId : null,
  }
}

export const endedPhoneView = (
  view: PhoneCallView,
  message: string,
  now: number,
): PhoneCallView => ({
  ...view,
  phase: 'ended',
  endText: message,
  duration: view.connectedAt ? now - view.connectedAt : view.duration,
})

export const presenceEndText = (frame: PresenceFrame) => endText(frame.state, frame.endReason)

export const isEndFrame = (frame: PresenceFrame) => isTerminalState(frame.state)

export const lateEndedView = (frame: PresenceFrame): PhoneCallView | null =>
  frame.chatSessionId
    ? {
        phase: 'ended',
        channel: 'phone',
        callId: frame.callId,
        name: frame.agentSlug ?? VOICE_COPY.agentFallback,
        connectedAt: null,
        duration: null,
        endText: presenceEndText(frame),
        muted: false,
        transcriptId: frame.chatSessionId,
      }
    : null
