import type { ServerFrame } from '../../api/chatFrames'

export interface Participant {
  email: string
}

export interface ParticipantsState {
  chatId: string | null
  participants: readonly Participant[]
}

export const NO_PARTICIPANTS: readonly Participant[] = []

export const participantsFrom = (frame: ServerFrame): readonly Participant[] | null =>
  frame.type === 'session_participants' ? frame.participants.map((p) => ({ email: p.email })) : null

export const isCoDrive = (participants: readonly Participant[]) => participants.length > 0

export const participantInitial = (email: string) => (email || '?').charAt(0).toUpperCase()
