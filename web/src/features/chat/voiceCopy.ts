export const VOICE_MESSAGES = {
  line_busy: 'The line is busy, try again in a few minutes',
  instructions_not_accessible: "You do not have access to this agent's instructions",
  voice_not_configured: 'Calls are not available on this instance right now',
  agent_voice_disabled: 'This agent does not take calls right now',
  agent_owner_deactivated: "This agent is paused: its owner's account is deactivated",
  agent_paused: 'This agent is paused',
  instructions_unavailable: "This agent's instructions are unavailable right now",
  instructions_too_long: "This agent's instructions are too long to use in a call",
  requires_postgres_backend:
    'Calls need the Postgres app-state backend, which this instance does not run',
  chat_access_denied: 'You do not have access to talk to this agent',
  agent_not_found: 'This agent no longer exists',
  microphone_denied: 'Microphone access is blocked. Allow it in the browser to call.',
  microphone_missing: 'No microphone was found',
  audio_unsupported: 'This browser cannot place calls',
  gateway_unavailable: 'Calls are not available right now, try again in a moment',
  ticket_expired: 'The call could not be connected, try again',
  refused: 'The call was refused',
  connection_lost: 'The connection was lost',
  generic: 'The call could not be connected',
} as const

export type VoiceMessageCode = keyof typeof VOICE_MESSAGES

const isMessageCode = (code: string): code is VoiceMessageCode => code in VOICE_MESSAGES

export const VOICE_END_REASONS: Readonly<Record<string, string>> = {
  allowance_exhausted: 'Call ended: the time for this call ran out',
  provider_connect_timeout: 'The agent did not pick up, try again',
  provider_lost: 'The call dropped',
  lease_lost: 'The call dropped',
  gateway_lost: 'The call dropped',
}

export const VOICE_COPY = {
  ended: 'Call ended',
  dropped: 'The call dropped',
  alreadyOnCall: 'You are already on a call.',
  alreadyOnPhone: 'You are already on a phone call.',
  hangUp: 'Hang up',
  mute: 'Mute',
  unmute: 'Unmute',
  transcript: 'Open transcript',
  close: 'Close',
  region: 'Call',
  agentFallback: 'Agent',
} as const

export type VoicePhase = 'ringing' | 'on_call' | 'ended'
export type VoiceChannel = 'browser' | 'phone'

export interface VoiceError {
  code?: string
  name?: string
  serverMessage?: string
}

export const endText = (state: string | null | undefined, reason: string | null | undefined) => {
  if (reason && VOICE_END_REASONS[reason]) return VOICE_END_REASONS[reason]
  return state === 'failed' ? VOICE_COPY.dropped : VOICE_COPY.ended
}

export const messageFor = (error: VoiceError): string => {
  const { code, name, serverMessage } = error
  if (code && isMessageCode(code)) return VOICE_MESSAGES[code]
  if (name === 'NotAllowedError') return VOICE_MESSAGES.microphone_denied
  if (name === 'NotFoundError' || name === 'OverconstrainedError') {
    return VOICE_MESSAGES.microphone_missing
  }
  return serverMessage || VOICE_MESSAGES.generic
}

export const closeText = (code: number, phase: VoicePhase): string => {
  if (code === 4401) return VOICE_MESSAGES.ticket_expired
  if (code === 4403) return VOICE_MESSAGES.refused
  if (code === 4503) return VOICE_MESSAGES.gateway_unavailable
  if (phase === 'on_call' && (code === 1000 || code === 1001)) return VOICE_COPY.ended
  if (phase === 'on_call') return VOICE_MESSAGES.connection_lost
  return VOICE_MESSAGES.generic
}

export const clock = (ms: number): string => {
  const total = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const mm = `${h && m < 10 ? '0' : ''}${m}`
  return `${h ? `${h}:` : ''}${mm}:${s < 10 ? '0' : ''}${s}`
}

export interface VoiceLine {
  phase: VoicePhase
  channel: VoiceChannel
  endText: string | null
  connectedAt: number | null
  duration: number | null
}

export const statusText = (view: VoiceLine): string => {
  if (view.phase === 'ended') return view.endText || VOICE_COPY.ended
  if (view.channel === 'phone') {
    return view.phase === 'on_call' ? 'On a phone call' : 'Phone call connecting…'
  }
  return view.phase === 'on_call' ? 'On a call' : 'Calling…'
}

export const timerText = (view: VoiceLine, now: number): string => {
  if (view.phase === 'on_call' && view.connectedAt) return clock(now - view.connectedAt)
  if (view.phase === 'ended' && view.duration !== null) return clock(view.duration)
  return ''
}
