import { isPreviewTool } from './dataApp'
import type { ChatMessage, DecisionCard } from './model'
import type { Segment } from './segments'
import { notesOf } from './userNotes'

export const answerShows = (
  message: ChatMessage,
  segments: readonly Segment[],
  decisions: Readonly<Record<string, DecisionCard>>,
): boolean =>
  message.streaming === true ||
  segments.some(
    (segment) =>
      segment.kind === 'steps' ||
      segment.kind === 'text' ||
      (segment.kind === 'decision' && decisions[segment.requestId]?.decision != null),
  ) ||
  (message.files?.length ?? 0) > 0 ||
  message.agentQuestion !== undefined ||
  notesOf(message).length > 0 ||
  message.parts.some(
    (part) =>
      part.type === 'tool' &&
      isPreviewTool(part.tool) &&
      part.state !== 'input-available' &&
      part.result !== undefined,
  )
