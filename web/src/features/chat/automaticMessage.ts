import { isSignInMessage } from '../chat-connections/signInReturn'
import { isDecisionMessage } from '../settings-changes/cardDecisions'
import { isFixRequest } from './badAnswer'
import type { ChatMessage } from './model'
import { messageText } from './segments'
import { isAskAgainMessage } from './timedOutApproval'
import type { Viewer } from './UserMessage'
import { userBlocks } from './userBlocks'

export const CONTINUE_MESSAGE = 'Continue where you stopped.'

const AUTOMATIC: readonly ((text: string) => boolean)[] = [
  (text) => text === CONTINUE_MESSAGE,
  isDecisionMessage,
  isSignInMessage,
  isAskAgainMessage,
  isFixRequest,
]

export const isAutomaticMessage = (message: ChatMessage, viewer: Viewer): boolean => {
  if (message.role !== 'user' || message.senderAgent || message.status === 'failed') return false
  if (message.senderEmail !== undefined && message.senderEmail !== viewer.email) return false
  const text = userBlocks(messageText(message.parts)).question.trim()
  return AUTOMATIC.some((matches) => matches(text))
}
