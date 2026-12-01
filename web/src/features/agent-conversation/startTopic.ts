import { toast } from '../../patterns/toast'
import { ApiError } from '../../api/errors'
import { validationMessage } from '../../api/errorMessages'
import { conversationApi } from './api'
import type { TopicItem } from './model'

export function topicLimitWords(err: unknown): string {
  const detail =
    err instanceof ApiError
      ? (err.detail as { code?: string; limit?: number } | undefined)
      : undefined
  if (detail?.code === 'topic_limit_reached')
    return detail.limit
      ? `You already have ${detail.limit} open topics with this agent. Mark one done to open another.`
      : 'You already have the most open topics allowed with this agent. Mark one done to open another.'
  return validationMessage(err) ?? 'The topic could not be started. Try again.'
}

export async function startTopic(agentId: string, onCreated: (topic: TopicItem) => void) {
  try {
    onCreated(await conversationApi.newTopic(agentId))
  } catch (err) {
    toast(topicLimitWords(err), 'error')
  }
}
