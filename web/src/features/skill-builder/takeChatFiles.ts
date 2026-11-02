import type { Conversation } from './useConversation'

export function takeChatFiles(conversation: Conversation, list: File[]) {
  const [first, ...rest] = list
  if (first)
    conversation.takeChatFile(
      first,
      list.length,
      rest.map((file) => file.name),
    )
}
