import type { ChatMessage } from './model'
import { messageText } from './segments'
import type { Viewer } from './UserMessage'
import { userBlocks } from './userBlocks'

const CARD_PREFIX = 'card:'

export const cardMsgId = (): string => `${CARD_PREFIX}${crypto.randomUUID()}`

const carriesMore = (message: ChatMessage): boolean => {
  if (message.files?.length || message.attachedArtifacts?.length || message.quote || message.about)
    return true
  const blocks = userBlocks(messageText(message.parts))
  return (
    blocks.files.length > 0 ||
    blocks.artifacts.length > 0 ||
    blocks.run !== null ||
    blocks.about !== null ||
    blocks.askContext !== null ||
    blocks.view !== null ||
    blocks.quote !== null ||
    blocks.replyTo !== null
  )
}

export const isAutomaticMessage = (message: ChatMessage, viewer: Viewer): boolean =>
  message.role === 'user' &&
  !message.senderAgent &&
  message.status !== 'failed' &&
  (message.senderEmail === undefined || message.senderEmail === viewer.email) &&
  (message.clientMsgId?.startsWith(CARD_PREFIX) ?? false) &&
  !carriesMore(message)
