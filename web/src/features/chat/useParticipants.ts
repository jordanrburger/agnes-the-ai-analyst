import { useCallback, useState } from 'react'
import type { ServerFrame } from '../../api/chatFrames'
import {
  isCoDrive,
  NO_PARTICIPANTS,
  participantsFrom,
  type Participant,
  type ParticipantsState,
} from './participants'

export const useParticipants = (chatId: string | null) => {
  const [state, setState] = useState<ParticipantsState>({
    chatId,
    participants: NO_PARTICIPANTS,
  })
  const participants: readonly Participant[] =
    state.chatId === chatId ? state.participants : NO_PARTICIPANTS
  const onFrame = useCallback(
    (frame: ServerFrame) => {
      const next = participantsFrom(frame)
      if (next) setState({ chatId, participants: next })
    },
    [chatId],
  )
  return { participants, coDrive: isCoDrive(participants), onFrame }
}
