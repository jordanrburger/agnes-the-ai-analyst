import type { ClientFrame, ServerFrame, UserMsgFrame } from '../../api/chatFrames'

export type UserMsgWire = UserMsgFrame & {
  reply_to_run_id?: string
  reply_to?: { turn_id: string; text: string; own?: boolean }
}

const SERVER_FRAME_TYPES = {
  ready: true,
  admission_ready: true,
  runner_ready: true,
  pong: true,
  full_refresh: true,
  session_renamed: true,
  user_msg: true,
  user_message_ack: true,
  user_message_nack: true,
  steer_result: true,
  error: true,
  token: true,
  activity: true,
  attachment_progress: true,
  tool_call: true,
  tool_result: true,
  assistant_message: true,
  done: true,
  cancelled: true,
  turn_merged: true,
  follow_up_taken: true,
  cancel_result: true,
  confirmation_required: true,
  approval_request: true,
  approval_resolved: true,
  question_request: true,
  question_resolved: true,
  question_answer_refused: true,
  approval_decision_refused: true,
  turn_state: true,
  standing_instruction: true,
  context_cleared: true,
  admin_change_request: true,
  admin_change_resolved: true,
  admin_change_done: true,
  outside_content: true,
} satisfies Record<ServerFrame['type'], true>

const REPLAYABLE_FRAME_TYPES: ReadonlySet<string> = new Set([
  'approval_request',
  'approval_resolved',
  'question_request',
  'question_resolved',
  'admin_change_request',
  'admin_change_resolved',
])

const CONTROL_FRAME_TYPES: ReadonlySet<string> = new Set([
  'ready',
  'admission_ready',
  'runner_ready',
  'full_refresh',
  'pong',
  'user_message_ack',
  'user_message_nack',
  'cancel_result',
  'steer_result',
])

const isServerFrame = (value: unknown): value is ServerFrame =>
  typeof value === 'object' &&
  value !== null &&
  'type' in value &&
  typeof value.type === 'string' &&
  Object.hasOwn(SERVER_FRAME_TYPES, value.type)

export const parseServerFrame = (raw: string): ServerFrame | null => {
  try {
    const data: unknown = JSON.parse(raw)
    return isServerFrame(data) ? data : null
  } catch {
    return null
  }
}

export const encodeClientFrame = (frame: ClientFrame | UserMsgWire): string => JSON.stringify(frame)

export const frameSeq = (frame: ServerFrame): number | null =>
  'seq' in frame && typeof frame.seq === 'number' ? frame.seq : null

export const isReplayDuplicate = (frame: ServerFrame, lastSeq: number | undefined): boolean => {
  if (CONTROL_FRAME_TYPES.has(frame.type)) return false
  const seq = frameSeq(frame)
  if (seq === null || lastSeq === undefined || seq > lastSeq) return false
  return !REPLAYABLE_FRAME_TYPES.has(frame.type)
}

export const withLastSeq = (wsUrl: string, lastSeq: number | undefined): string =>
  lastSeq !== undefined && lastSeq > 0
    ? `${wsUrl}${wsUrl.includes('?') ? '&' : '?'}last_seq=${lastSeq}`
    : wsUrl
