import { toast } from '../../patterns/toast'
import { ApiError } from '../../api/errors'
import { validationMessage } from '../../api/errorMessages'
import { conversationApi } from './api'
import type { TopicItem } from './model'

function topicLimitWords(err: unknown): string {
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
  const prompt = (
    window as unknown as {
      promptModal?: (o: Record<string, string>) => Promise<string | null>
    }
  ).promptModal
  if (typeof prompt !== 'function') return
  const raw = await prompt({
    title: 'New topic',
    message: 'A topic keeps its own history next to your main conversation with this agent.',
    placeholder: 'Topic title',
    confirmText: 'Start topic',
  })
  if (raw === null || raw === undefined) return
  const title = raw.trim()
  if (!title) {
    toast('Give the topic a title to start it.', 'info')
    return
  }
  try {
    onCreated(await conversationApi.newTopic(agentId, title))
  } catch (err) {
    toast(topicLimitWords(err), 'error')
  }
}
