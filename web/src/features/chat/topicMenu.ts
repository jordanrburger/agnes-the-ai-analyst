import { ApiError } from '../../api/errors'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { topicLimitWords } from '../agent-conversation/startTopic'

export const UNTITLED_TOPIC = 'New topic'

export interface TopicMenuInput {
  topicsOn: boolean
  kind: string | null | undefined
  closed: boolean
  onNew: () => void
  onRename: () => void
  onDone: () => void
  onDelete: () => void
  onMain: () => void
}

export function topicMenuHead(input: TopicMenuInput): OverflowMenuItem[] {
  if (!input.topicsOn || (input.kind !== 'main' && input.kind !== 'topic')) return []
  const items: OverflowMenuItem[] = [{ label: 'New topic', onSelect: input.onNew }]
  if (input.kind === 'topic')
    items.push({ label: 'Back to main conversation', onSelect: input.onMain })
  if (input.kind === 'topic' && !input.closed) {
    items.push(
      { label: 'Rename topic…', onSelect: input.onRename, keepFocus: true },
      { label: 'Mark done', onSelect: input.onDone },
    )
  }
  return items
}

export function topicMenuTail(input: TopicMenuInput): OverflowMenuItem[] {
  if (!input.topicsOn || input.kind !== 'topic') return []
  return [{ label: 'Delete topic…', onSelect: input.onDelete, danger: true, separator: true }]
}

export function topicTitle(title: string | null | undefined): string {
  return title || UNTITLED_TOPIC
}

export function deleteTopicError(err: unknown): string {
  const code =
    err instanceof ApiError ? (err.detail as { code?: string } | undefined)?.code : undefined
  if (code === 'topic_has_task')
    return "This topic receives an agent task's results. Mark it done instead."
  if (code === 'turn_running')
    return 'The agent is still answering in this topic. Try again when the answer is done.'
  return 'The topic could not be deleted. Try again.'
}

export function continueTopicError(err: unknown): string {
  const code =
    err instanceof ApiError ? (err.detail as { code?: string } | undefined)?.code : undefined
  if (code === 'turn_running') return 'Wait for this answer to finish, then try again.'
  if (code === 'session_restricted')
    return 'This conversation is held as sensitive, so it cannot be continued in a topic.'
  return topicLimitWords(err)
}
